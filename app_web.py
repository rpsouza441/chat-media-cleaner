import argparse
import errno
import importlib.util
import json
import mimetypes
import os
import random
import string
import threading
import time
import urllib.parse
import webbrowser
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import triagem

STREAM_CHUNK_SIZE = 65536
CLIENT_DISCONNECT_WINERRORS = frozenset({10053, 10054})
CLIENT_DISCONNECT_ERRNOS = frozenset({
    errno.EPIPE,
    errno.ECONNRESET,
    errno.ECONNABORTED,
})


def _is_client_disconnect(exc: BaseException) -> bool:
    if isinstance(exc, (BrokenPipeError, ConnectionAbortedError, ConnectionResetError)):
        return True
    if isinstance(exc, OSError):
        if getattr(exc, 'winerror', None) in CLIENT_DISCONNECT_WINERRORS:
            return True
        if getattr(exc, 'errno', None) in CLIENT_DISCONNECT_ERRNOS:
            return True
    return False


class SessionCache:
    """Índice em memória por sessão com invalidação automática por mtime/tamanho."""

    def __init__(self, max_entries: int = 8):
        self._lock = threading.Lock()
        self._entries = {}
        self._max_entries = max_entries

    def get(self, session_id: str):
        sess_file = CACHE_DIR / session_id / 'sessao.json'
        if not sess_file.is_file():
            return None
        st = sess_file.stat()
        key = (st.st_mtime_ns, st.st_size)
        with self._lock:
            cached = self._entries.get(session_id)
            if cached and cached['key'] == key:
                return cached
        data = json.loads(sess_file.read_text(encoding='utf-8'))
        by_id = {int(it['id']): it for it in data.get('items', [])}
        entry = {'key': key, 'data': data, 'by_id': by_id, 'file': sess_file}
        with self._lock:
            if len(self._entries) >= self._max_entries and session_id not in self._entries:
                oldest = next(iter(self._entries))
                self._entries.pop(oldest, None)
            self._entries[session_id] = entry
        return entry

    def invalidate(self, session_id: str):
        with self._lock:
            self._entries.pop(session_id, None)


SESSION_CACHE = SessionCache()

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / '.cache_triagem'
CONFIG_PATH = BASE_DIR / 'config.json'
WEB_DIR = BASE_DIR / 'web_ui'

OCR_INSTALL_HINT = (
    'Windows (preservando DirectML): '
    '.venv\\Scripts\\python.exe -m pip install -r requirements-ocr.txt && '
    '.venv\\Scripts\\python.exe -m pip install --no-deps rapidocr-onnxruntime | '
    'Debian/Linux: .venv/bin/python -m pip install rapidocr-onnxruntime'
)

DEFAULT_CONFIG = {
    'face_threshold': 0.65,
    'review_threshold': 0.40,
    'clip_threshold': 0.60,
    'doc_threshold': 0.55,
    'use_clip': True,
    'use_ocr': False,
    'profile': 'limpar_mensagens',
    'folder_map': dict(triagem.PROFILE_CLEAN_MESSAGES),
    'preserve_subfolders': True,
    'move': True,
}


def is_ocr_package_installed() -> bool:
    return importlib.util.find_spec('rapidocr_onnxruntime') is not None


def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.is_file():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
            for k in ('face_threshold', 'review_threshold', 'clip_threshold', 'doc_threshold',
                      'use_clip', 'preserve_subfolders', 'move'):
                if k in saved:
                    cfg[k] = saved[k]
            # Cada nova abertura do painel inicia com OCR desligado, mesmo com config legada ligada.
            cfg['use_ocr'] = False
            if saved.get('profile') == 'personalizado' and isinstance(saved.get('folder_map'), dict):
                cfg['profile'] = 'personalizado'
                cfg['folder_map'].update(saved['folder_map'])
            else:
                cfg['profile'] = 'limpar_mensagens'
                cfg['folder_map'] = dict(triagem.PROFILE_CLEAN_MESSAGES)
        except Exception:
            pass
    return cfg


def save_config(cfg):
    to_save = dict(cfg)
    # Nunca persiste OCR ligado como padrão permanente entre aberturas.
    to_save['use_ocr'] = False
    CONFIG_PATH.write_text(json.dumps(to_save, indent=2, ensure_ascii=False), encoding='utf-8')


def session_mode_label(session_data: dict) -> str:
    if not session_data.get('use_ocr', False):
        return 'Análise rápida'
    if session_data.get('ocr_available', False):
        return 'Com leitura de texto'
    return 'OCR indisponível'


def reclassify_session_items(session_data: dict, params: dict, overrides: dict | None = None):
    """Fonte única de classificação no servidor (idêntica à CLI)."""
    face_t = float(params.get('face_threshold', 0.65))
    rev_t = float(params.get('review_threshold', 0.40))
    clip_t = float(params.get('clip_threshold', 0.60))
    doc_t = float(params.get('doc_threshold', 0.55))
    use_clip = bool(params.get('use_clip', True))
    exif_preserve = bool(params.get('exif_photo_preserve', True))
    overrides = overrides if overrides is not None else (session_data.get('overrides') or {})

    items_out = []
    counts = {
        'Com_Rosto': 0,
        'Fotos_Outros': 0,
        'Documentos': 0,
        'Prints_Mensagens': 0,
        'Revisar': 0,
    }
    sizes_by_cat = {k: 0 for k in counts}
    rule_v6_promoted = 0

    for it in session_data.get('items', []):
        raw = it.get('raw')
        auto_cat, auto_reason, score_val, area_val = triagem.classify_from_analysis(
            raw,
            face_threshold=face_t,
            review_threshold=rev_t,
            clip_threshold=clip_t,
            doc_threshold=doc_t,
            use_clip=use_clip,
            exif_photo_preserve=exif_preserve,
        )
        if auto_cat == 'Sem_Rosto':
            auto_cat = 'Revisar'
        if auto_reason.startswith('exif_foto_provavel:'):
            rule_v6_promoted += 1

        ov_entry = overrides.get(str(it['id']))
        manual_cat = None
        if isinstance(ov_entry, str):
            manual_cat = ov_entry
        elif isinstance(ov_entry, dict):
            if (
                raw
                and ov_entry.get('file_size') == raw.get('file_size')
                and ov_entry.get('file_mtime_ns') == raw.get('file_mtime_ns')
            ):
                manual_cat = ov_entry.get('category')

        final_cat = manual_cat or auto_cat
        if final_cat not in counts:
            final_cat = 'Revisar'
        reason_code = f'manual ({auto_reason})' if manual_cat else auto_reason
        file_size = int((raw or {}).get('file_size') or it.get('file_size') or 0)
        counts[final_cat] += 1
        sizes_by_cat[final_cat] += file_size

        has_identity = bool(
            raw
            and raw.get('file_size') is not None
            and raw.get('file_mtime_ns') is not None
            and raw.get('file_sha256')
        )

        items_out.append({
            'id': it['id'],
            'name': it['name'],
            'rel': it['rel'],
            'thumb': it.get('thumb'),
            'category': final_cat,
            'auto_category': auto_cat,
            'reason': reason_code,
            'reason_pt': triagem.humanize_reason(reason_code),
            'score': round(float(score_val), 4),
            'face_area': round(float(area_val), 4),
            'file_size': file_size,
            'is_manual': bool(manual_cat),
            'error': it.get('error'),
            'has_identity': has_identity,
            'ocr_status': (raw or {}).get('ocr_status', 'off'),
        })

    return {
        'items': items_out,
        'counts': counts,
        'sizes_by_cat': sizes_by_cat,
        'mode_label': session_mode_label(session_data),
        'needs_reanalysis': session_data.get('schema_version', 1) < triagem.SCHEMA_VERSION,
        'ocr_available': session_data.get('ocr_available', False),
        'use_ocr': session_data.get('use_ocr', False),
        'rules_version': triagem.RULES_VERSION,
        'session_rules_version': session_data.get('rules_version', '4.0'),
        'rule_v6_promoted': rule_v6_promoted,
    }


class AppState:
    def __init__(self):
        self.lock = threading.Lock()
        self.face_session = None
        self.clip_model = None
        self.ocr_model = None
        self.job = {
            'running': False,
            'kind': None,
            'phase': '',
            'done': 0,
            'total': 0,
            'rate': 0.0,
            'eta': '',
            'current_file': '',
            'session_id': None,
            'error': None,
            'errors_count': 0,
            'result': None,
        }
        self.stop_event = threading.Event()
        self.metrics_lock = threading.Lock()
        self.client_aborts = 0
        self.image_timings = deque(maxlen=200)

    def record_image_timing(self, kind: str, lookup_ms: float, read_ms: float, send_ms: float, size_bytes: int, aborted: bool):
        with self.metrics_lock:
            if aborted:
                self.client_aborts += 1
            self.image_timings.append({
                'kind': kind,
                'lookup_ms': round(lookup_ms, 2),
                'read_ms': round(read_ms, 2),
                'send_ms': round(send_ms, 2),
                'bytes': size_bytes,
                'aborted': aborted,
            })

    def get_metrics(self):
        with self.metrics_lock:
            return {
                'client_aborts': self.client_aborts,
                'recent': list(self.image_timings)[-40:],
            }

    def ensure_models(self, use_clip=True, use_ocr=False):
        if self.face_session is None:
            self.face_session = triagem.detector()
        if use_clip and self.clip_model is None:
            from clip_classifier import ClipClassifier

            self.clip_model = ClipClassifier()
        if use_ocr and self.ocr_model is None:
            from ocr_signals import LocalOcrAnalyzer

            self.ocr_model = LocalOcrAnalyzer()

    def start_analysis(self, folder: str, sample: int, use_clip: bool, use_ocr: bool = False):
        if not isinstance(use_ocr, bool):
            raise ValueError('O campo use_ocr deve ser booleano (true ou false).')
        if not isinstance(use_clip, bool):
            raise ValueError('O campo use_clip deve ser booleano (true ou false).')
        if use_ocr and not is_ocr_package_installed():
            err = ValueError(f'OCR opcional não instalado. {OCR_INSTALL_HINT}')
            err.ocr_missing = True
            raise err

        with self.lock:
            if self.job['running']:
                raise RuntimeError('Já existe uma tarefa em andamento.')
            root = Path(folder).resolve()
            if not root.is_dir():
                raise ValueError(f'Pasta não encontrada: {root}')
            if root == root.parent:
                raise ValueError('Selecione uma pasta dentro da unidade (não a raiz inteira).')

            self.stop_event.clear()
            session_id = time.strftime('%Y%m%d_%H%M%S') + '_' + ''.join(random.choices(string.ascii_lowercase + string.digits, k=4))
            self.job = {
                'running': True,
                'kind': 'analyze',
                'phase': 'Escaneando pasta e carregando modelos...',
                'done': 0,
                'total': 0,
                'rate': 0.0,
                'eta': 'calculando...',
                'current_file': '',
                'session_id': session_id,
                'error': None,
                'errors_count': 0,
                'result': None,
            }

        thread = threading.Thread(
            target=self._run_analysis_worker,
            args=(session_id, root, sample, use_clip, use_ocr),
            daemon=True,
        )
        thread.start()
        return session_id

    def _run_analysis_worker(self, session_id: str, root: Path, sample: int, use_clip: bool, use_ocr: bool):
        try:
            files, scan_errors = triagem.scan(root)
            if not files:
                raise ValueError('Nenhuma imagem compatível encontrada nesta pasta.')
            is_sample = sample > 0 and len(files) > sample
            if is_sample:
                files = random.Random(42).sample(sorted(files), sample)
            else:
                files = sorted(files)

            with self.lock:
                self.job['total'] = len(files)
                self.job['phase'] = (
                    'Carregando detector de rostos, CLIP e OCR...'
                    if use_ocr
                    else 'Carregando análise rápida (rostos + CLIP)...'
                )

            self.ensure_models(use_clip=use_clip, use_ocr=use_ocr)
            active_ocr = self.ocr_model if use_ocr else None

            sess_dir = CACHE_DIR / session_id
            thumbs_dir = sess_dir / 'thumbs'
            thumbs_dir.mkdir(parents=True, exist_ok=True)

            items = []
            errors_count = 0
            start = time.monotonic()
            total = len(files)

            with self.lock:
                self.job['phase'] = 'Analisando com leitura de texto' if use_ocr else 'Analisando em modo rápido'

            for idx, p in enumerate(files):
                if self.stop_event.is_set():
                    break
                thumb_name = f'{idx:06d}.jpg'
                thumb_path = thumbs_dir / thumb_name
                rel = str(p.relative_to(root)).replace('\\', '/')
                try:
                    raw = triagem.analyze_photo(
                        self.face_session,
                        p,
                        clip=self.clip_model if use_clip else None,
                        ocr=active_ocr,
                        thumb_path=thumb_path,
                        compute_hash=True,
                    )
                    error_msg = None
                except Exception as exc:
                    raw = None
                    error_msg = str(exc)
                    errors_count += 1

                items.append({
                    'id': idx,
                    'path': str(p),
                    'rel': rel,
                    'name': p.name,
                    'thumb': thumb_name if thumb_path.is_file() else None,
                    'raw': raw,
                    'error': error_msg,
                })

                done = idx + 1
                elapsed = max(0.001, time.monotonic() - start)
                rate = done / elapsed
                eta = triagem._format_eta((total - done) / rate) if done < total else '0s'
                with self.lock:
                    self.job['done'] = done
                    self.job['rate'] = round(rate, 2)
                    self.job['eta'] = eta
                    self.job['current_file'] = rel
                    self.job['errors_count'] = errors_count

            session_data = {
                'schema_version': triagem.SCHEMA_VERSION,
                'engine_version': triagem.ENGINE_VERSION,
                'rules_version': triagem.RULES_VERSION,
                'session_id': session_id,
                'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                'root': str(root),
                'is_sample': is_sample,
                'total_scanned': len(files),
                'total_analyzed': len(items),
                'stopped_early': self.stop_event.is_set(),
                'scan_errors': scan_errors,
                'errors_count': errors_count,
                'use_clip': use_clip,
                'use_ocr': use_ocr,
                'ocr_available': bool(active_ocr and active_ocr.available) if use_ocr else False,
                'overrides': {},
                'items': items,
            }
            (sess_dir / 'sessao.json').write_text(
                json.dumps(session_data, ensure_ascii=False), encoding='utf-8'
            )

            with self.lock:
                self.job['running'] = False
                self.job['phase'] = 'Análise interrompida (parcial salva)' if self.stop_event.is_set() else 'Análise concluída'
                self.job['result'] = {
                    'session_id': session_id,
                    'total_analyzed': len(items),
                    'stopped_early': self.stop_event.is_set(),
                    'errors_count': errors_count,
                    'mode_label': session_mode_label(session_data),
                }
        except Exception as exc:
            with self.lock:
                self.job['running'] = False
                self.job['error'] = str(exc)

    def start_execute(
        self,
        session_id: str,
        folder_map: dict,
        move: bool,
        preserve_subfolders: bool,
        out_dir: str = '',
        params: dict | None = None,
        overrides: dict | None = None,
        decisions: list | None = None,
    ):
        with self.lock:
            if self.job['running']:
                raise RuntimeError('Já existe uma tarefa em andamento.')
            sess_file = CACHE_DIR / session_id / 'sessao.json'
            if not sess_file.is_file():
                raise ValueError('Sessão de análise não encontrada.')
            sess_data = json.loads(sess_file.read_text(encoding='utf-8'))
            if sess_data.get('schema_version', 1) < triagem.SCHEMA_VERSION and move:
                raise ValueError('Sessão antiga sem hash de integridade. Faça uma nova análise antes de mover.')

            root = Path(sess_data['root']).resolve()
            by_id = {int(it['id']): it for it in sess_data.get('items', [])}

            # Revalida categorias no servidor com os parâmetros e ajustes confirmados.
            reclassified = reclassify_session_items(
                sess_data,
                params or {},
                overrides=overrides if overrides is not None else sess_data.get('overrides'),
            )
            valid_by_id = {int(it['id']): it for it in reclassified['items']}

            if decisions is not None:
                selected_ids = []
                seen = set()
                for dec in decisions:
                    item_id = int(dec['id'])
                    if item_id in seen:
                        raise ValueError(f'Item repetido no plano: id={item_id}')
                    if item_id not in by_id:
                        raise ValueError(f'Item desconhecido na sessão: id={item_id}')
                    seen.add(item_id)
                    selected_ids.append(item_id)
            else:
                selected_ids = list(valid_by_id.keys())

            resolved_items = []
            for item_id in selected_ids:
                src_item = by_id[item_id]
                v_item = valid_by_id[item_id]
                raw = src_item.get('raw') or {}
                p = Path(src_item['path']).resolve()
                if root not in p.parents:
                    raise ValueError(f'Caminho fora da pasta raiz: {p}')

                target_folder = (folder_map.get(v_item['category']) or '').strip()
                if target_folder:
                    if src_item.get('error') or not v_item['has_identity']:
                        raise ValueError(f'Item com erro ou identidade incompleta bloqueado: {src_item["name"]}')

                resolved_items.append({
                    'id': item_id,
                    'path': str(p),
                    'category': v_item['category'],
                    'reason': v_item['reason'],
                    'score': v_item['score'],
                    'face_area': v_item['face_area'],
                    'file_size': raw.get('file_size'),
                    'file_mtime_ns': raw.get('file_mtime_ns'),
                    'file_sha256': raw.get('file_sha256'),
                })

            target_out = Path(out_dir).resolve() if out_dir.strip() else None
            if target_out is not None and (target_out == root or root in target_out.parents):
                raise ValueError('A pasta de saída não pode estar dentro da pasta de origem.')

            self.stop_event.clear()
            self.job = {
                'running': True,
                'kind': 'execute',
                'phase': 'Movendo arquivos...' if move else 'Copiando arquivos...',
                'done': 0,
                'total': len(resolved_items),
                'rate': 0.0,
                'eta': 'calculando...',
                'current_file': '',
                'session_id': session_id,
                'error': None,
                'errors_count': 0,
                'result': None,
            }

        thread = threading.Thread(
            target=self._run_execute_worker,
            args=(root, resolved_items, folder_map, move, preserve_subfolders, target_out),
            daemon=True,
        )
        thread.start()

    def _run_execute_worker(
        self,
        root: Path,
        items: list,
        folder_map: dict,
        move: bool,
        preserve_subfolders: bool,
        out_dir: Path | None = None,
    ):
        try:
            start = time.monotonic()

            def on_progress(done, total, filename, action):
                elapsed = max(0.001, time.monotonic() - start)
                rate = done / elapsed
                eta = triagem._format_eta((total - done) / rate) if done < total else '0s'
                with self.lock:
                    self.job['done'] = done
                    self.job['rate'] = round(rate, 1)
                    self.job['eta'] = eta
                    self.job['current_file'] = f'{filename} -> {action}'

            res = triagem.execute_plan(
                root=root,
                items=items,
                folder_map=folder_map,
                move=move,
                preserve_subfolders=preserve_subfolders,
                out_dir=out_dir,
                progress_cb=on_progress,
                stop_event=self.stop_event,
            )
            with self.lock:
                self.job['running'] = False
                self.job['phase'] = 'Execução interrompida (parcial salva)' if res.get('stopped_early') else 'Execução concluída'
                self.job['result'] = res
        except Exception as exc:
            with self.lock:
                self.job['running'] = False
                self.job['error'] = str(exc)


STATE = AppState()


def list_directory(path_str: str):
    if not path_str:
        if os.name == 'nt':
            drives = [f'{c}:\\' for c in string.ascii_uppercase if Path(f'{c}:\\').exists()]
            return {'current': '', 'parent': '', 'dirs': [{'name': d, 'path': d} for d in drives]}
        path_str = str(Path.home())

    p = Path(path_str).resolve()
    if not p.is_dir():
        raise ValueError(f'Pasta inválida: {p}')

    dirs = []
    try:
        for entry in sorted(p.iterdir(), key=lambda e: e.name.lower()):
            if entry.is_dir() and not entry.name.startswith('.'):
                dirs.append({'name': entry.name, 'path': str(entry)})
    except PermissionError:
        pass

    parent = '' if p == p.parent else str(p.parent)
    return {'current': str(p), 'parent': parent, 'dirs': dirs}


def list_sessions():
    if not CACHE_DIR.is_dir():
        return []
    out = []
    for d in sorted(CACHE_DIR.iterdir(), reverse=True):
        f = d / 'sessao.json'
        if f.is_file():
            try:
                data = json.loads(f.read_text(encoding='utf-8'))
                out.append({
                    'session_id': data['session_id'],
                    'created_at': data.get('created_at', ''),
                    'root': data.get('root', ''),
                    'total_analyzed': data.get('total_analyzed', 0),
                    'is_sample': data.get('is_sample', False),
                    'stopped_early': data.get('stopped_early', False),
                    'schema_version': data.get('schema_version', 1),
                    'mode_label': session_mode_label(data),
                })
            except Exception:
                pass
    return out[:20]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, payload, status=HTTPStatus.OK):
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, content_type: str | None = None, cache_control: str | None = None):
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        data = path.read_bytes()
        ctype = content_type or mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
        self.send_response(HTTPStatus.OK)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        if cache_control:
            self.send_header('Cache-Control', cache_control)
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError as exc:
            if _is_client_disconnect(exc):
                STATE.record_image_timing('static', 0.0, 0.0, 0.0, len(data), aborted=True)
                return
            raise

    def _send_file_stream(self, path: Path, kind: str, lookup_ms: float):
        """Envia imagem em blocos de 64 KB com tamanho conhecido, tratando desconexão apenas no envio."""
        t_open = time.perf_counter()
        try:
            st = path.stat()
            if not path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            fobj = path.open('rb')
        except FileNotFoundError:
            self.send_error(HTTPStatus.NOT_FOUND, 'Arquivo não encontrado')
            return
        except PermissionError:
            self.send_error(HTTPStatus.FORBIDDEN, 'Sem permissão para ler arquivo')
            return
        except OSError as exc:
            self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR, f'Erro de leitura: {exc}')
            return

        size = st.st_size
        ctype = mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
        read_ms = 0.0
        send_ms = 0.0
        aborted = False

        try:
            with fobj:
                t_r0 = time.perf_counter()
                first_chunk = fobj.read(STREAM_CHUNK_SIZE)
                read_ms += (time.perf_counter() - t_r0) * 1000.0
                open_plus_first_ms = (time.perf_counter() - t_open) * 1000.0

                self.send_response(HTTPStatus.OK)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(size))
                self.send_header('Cache-Control', 'private, max-age=3600')
                self.send_header('Server-Timing', f'session;dur={lookup_ms:.1f}, open;dur={open_plus_first_ms:.1f}')
                self.end_headers()

                chunk = first_chunk
                while chunk:
                    t_s0 = time.perf_counter()
                    try:
                        self.wfile.write(chunk)
                    except OSError as exc:
                        if _is_client_disconnect(exc):
                            aborted = True
                            break
                        raise
                    send_ms += (time.perf_counter() - t_s0) * 1000.0

                    t_r0 = time.perf_counter()
                    chunk = fobj.read(STREAM_CHUNK_SIZE)
                    read_ms += (time.perf_counter() - t_r0) * 1000.0
        finally:
            STATE.record_image_timing(kind, lookup_ms, read_ms, send_ms, size, aborted=aborted)

    def _read_json(self):
        length = int(self.headers.get('Content-Length', '0'))
        raw = self.rfile.read(length) if length > 0 else b'{}'
        return json.loads(raw.decode('utf-8'))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == '/' or path == '/index.html':
            return self._send_file(WEB_DIR / 'index.html', 'text/html; charset=utf-8')

        if path.startswith('/static/'):
            rel = path[len('/static/'):]
            target = (WEB_DIR / rel).resolve()
            if WEB_DIR.resolve() in target.parents and target.is_file():
                return self._send_file(target)
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if path == '/api/config':
            return self._send_json(load_config())

        if path == '/api/ocr-status':
            return self._send_json({
                'installed': is_ocr_package_installed(),
                'install_hint': OCR_INSTALL_HINT,
            })

        if path == '/api/status':
            with STATE.lock:
                return self._send_json(dict(STATE.job))

        if path == '/api/metrics':
            return self._send_json(STATE.get_metrics())

        if path == '/api/sessions':
            return self._send_json({'sessions': list_sessions()})

        if path == '/api/browse':
            target = qs.get('path', [''])[0]
            try:
                return self._send_json(list_directory(target))
            except Exception as exc:
                return self._send_json({'error': str(exc)}, HTTPStatus.BAD_REQUEST)

        if path.startswith('/api/session/'):
            sid = path.split('/')[-1]
            sess_file = CACHE_DIR / sid / 'sessao.json'
            if not sess_file.is_file():
                return self._send_json({'error': 'Sessão não encontrada.'}, HTTPStatus.NOT_FOUND)
            return self._send_file(sess_file, 'application/json; charset=utf-8')

        if path.startswith('/thumb/'):
            parts = path.strip('/').split('/')
            if len(parts) == 3:
                _, sid, fname = parts
                return self._send_file_stream(CACHE_DIR / sid / 'thumbs' / Path(fname).name, 'thumb', 0.0)

        if path.startswith('/image/'):
            parts = path.strip('/').split('/')
            if len(parts) == 3:
                _, sid, idx_str = parts
                t0 = time.perf_counter()
                cached = SESSION_CACHE.get(sid)
                lookup_ms = (time.perf_counter() - t0) * 1000.0
                if cached is not None:
                    try:
                        idx = int(idx_str)
                    except ValueError:
                        self.send_error(HTTPStatus.BAD_REQUEST)
                        return
                    item = cached['by_id'].get(idx)
                    if item is not None:
                        return self._send_file_stream(Path(item['path']), 'original', lookup_ms)

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json()
        except Exception as exc:
            return self._send_json({'error': f'JSON inválido: {exc}'}, HTTPStatus.BAD_REQUEST)

        try:
            if path == '/api/config':
                cfg = load_config()
                for k, v in body.items():
                    if k == 'folder_map' and isinstance(v, dict):
                        cfg['folder_map'].update(v)
                    elif k == 'use_ocr':
                        cfg['use_ocr'] = False
                    elif k in cfg:
                        cfg[k] = v
                save_config(cfg)
                return self._send_json({'ok': True, 'config': cfg})

            if path == '/api/analyze':
                raw_ocr = body.get('use_ocr', False)
                raw_clip = body.get('use_clip', True)
                if not isinstance(raw_ocr, bool):
                    return self._send_json({'error': 'use_ocr deve ser booleano.'}, HTTPStatus.BAD_REQUEST)
                if not isinstance(raw_clip, bool):
                    return self._send_json({'error': 'use_clip deve ser booleano.'}, HTTPStatus.BAD_REQUEST)
                try:
                    sid = STATE.start_analysis(
                        folder=body.get('folder', ''),
                        sample=int(body.get('sample', 0)),
                        use_clip=raw_clip,
                        use_ocr=raw_ocr,
                    )
                except ValueError as exc:
                    payload = {'error': str(exc)}
                    if getattr(exc, 'ocr_missing', False):
                        payload['ocr_missing'] = True
                        payload['install_hint'] = OCR_INSTALL_HINT
                    return self._send_json(payload, HTTPStatus.BAD_REQUEST)
                return self._send_json({'ok': True, 'session_id': sid})

            if path == '/api/reclassify':
                sid = body.get('session_id', '')
                sess_file = CACHE_DIR / sid / 'sessao.json'
                if not sess_file.is_file():
                    return self._send_json({'error': 'Sessão não encontrada.'}, HTTPStatus.NOT_FOUND)
                data = json.loads(sess_file.read_text(encoding='utf-8'))
                res = reclassify_session_items(data, body, overrides=body.get('overrides'))
                return self._send_json(res)

            if path == '/api/stop':
                STATE.stop_event.set()
                with STATE.lock:
                    if STATE.job['running']:
                        STATE.job['phase'] = 'Parando após o arquivo atual...'
                return self._send_json({'ok': True})

            if path == '/api/overrides':
                sid = body.get('session_id', '')
                overrides = body.get('overrides', {})
                sess_file = CACHE_DIR / sid / 'sessao.json'
                if not sess_file.is_file():
                    return self._send_json({'error': 'Sessão não encontrada.'}, HTTPStatus.NOT_FOUND)
                data = json.loads(sess_file.read_text(encoding='utf-8'))
                by_id = {str(it['id']): it for it in data.get('items', [])}
                normalized = {}
                for k, val in overrides.items():
                    if k not in by_id:
                        continue
                    raw = by_id[k].get('raw') or {}
                    cat = val['category'] if isinstance(val, dict) else str(val)
                    normalized[k] = {
                        'category': cat,
                        'file_size': raw.get('file_size'),
                        'file_mtime_ns': raw.get('file_mtime_ns'),
                    }
                data['overrides'] = normalized
                sess_file.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
                SESSION_CACHE.invalidate(sid)
                return self._send_json({'ok': True, 'overrides': normalized})

            if path == '/api/execute':
                STATE.start_execute(
                    session_id=body['session_id'],
                    folder_map=body['folder_map'],
                    move=bool(body.get('move', True)),
                    preserve_subfolders=bool(body.get('preserve_subfolders', True)),
                    out_dir=str(body.get('out_dir', '')),
                    params=body.get('params'),
                    overrides=body.get('overrides'),
                    decisions=body.get('decisions'),
                )
                return self._send_json({'ok': True})

            if path == '/api/undo':
                csv_path = body.get('csv_path', '').strip()
                res = triagem.undo(csv_path)
                return self._send_json({'ok': True, 'result': res})

            if path == '/api/open-folder':
                target = Path(body.get('path', ''))
                if os.name == 'nt' and target.exists():
                    os.startfile(target)
                    return self._send_json({'ok': True})
                return self._send_json({'ok': False, 'error': 'Disponível apenas no Windows local.'})

        except Exception as exc:
            return self._send_json({'error': str(exc)}, HTTPStatus.BAD_REQUEST)

        self.send_error(HTTPStatus.NOT_FOUND)


class ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False


def main():
    parser = argparse.ArgumentParser(description='Painel Web Interativo — Chat Media Cleaner')
    parser.add_argument('--host', default='127.0.0.1', help='Host para escutar (use 0.0.0.0 no Debian/servidor).')
    parser.add_argument('--port', type=int, default=8765, help='Porta HTTP (padrão: 8765).')
    parser.add_argument('--sem-abrir', action='store_true', help='Não abre o navegador automaticamente.')
    args = parser.parse_args()

    try:
        server = ExclusiveThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as exc:
        raise SystemExit(f'Erro: porta {args.port} já está em uso por outra instância do app_web.py ({exc}).')
    url = f'http://{"127.0.0.1" if args.host == "0.0.0.0" else args.host}:{args.port}'
    print(f'Painel Web rodando em: {url}')
    if args.host == '0.0.0.0':
        print(f'Acessível também pela rede/Tailscale na porta {args.port}.')
    print('Pressione Ctrl+C para encerrar.')

    if not args.sem_abrir and os.name == 'nt':
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nEncerrando servidor...')
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
