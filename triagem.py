import argparse
import csv
import hashlib
import json
import os
import random
import shutil
import tempfile
import time
import urllib.request
from collections import Counter
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps
import pillow_heif

pillow_heif.register_heif_opener()

SCHEMA_VERSION = 2
ENGINE_VERSION = '6.0'
RULES_VERSION = '6.0'

URL = 'https://huggingface.co/immich-app/buffalo_l/resolve/main/detection/model.onnx'
SHA = '5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91'
EXT = frozenset('.jpg .jpeg .jfif .png .webp .heic .heif .bmp .tif .tiff'.split())
SCREENSHOT_PREFIXES = ('screenshot', 'captura', 'screen_', 'img_screenshot')
STRIDE_BY_COUNT = {12800: 8, 3200: 16, 800: 32}
IMPORTANT_CATEGORIES = frozenset({'Com_Rosto', 'Fotos_Outros', 'Documentos'})

PROFILE_CLEAN_MESSAGES = {
    'Com_Rosto': '',
    'Fotos_Outros': '',
    'Documentos': '',
    'Prints_Mensagens': 'Prints_Mensagens',
    'Revisar': '',
}

REASON_LABELS_PT = {
    'rosto_ok': 'Rosto confiável detectado',
    'multiquadro': 'Imagem animada ou multiquadro',
    'imagem_pequena': 'Imagem muito pequena para decisão automática',
    'print_com_rosto': 'Possível print com rosto pequeno',
    'rosto_muito_pequeno': 'Rosto muito pequeno na imagem',
    'score_intermediario': 'Indício parcial de rosto',
    'clip_desligado': 'CLIP desligado — mantida para revisão',
    'ocr_documento': 'Texto de documento ou comprovante identificado',
    'conflito_doc_mensagem': 'Dúvida entre documento e mensagem',
    'duvida_doc_ou_mensagem': 'Dúvida entre documento e mensagem',
    'saudacao_sobre_paisagem': 'Saudação ou frase sobre paisagem',
    'cartao_mensagem_ocr': 'Cartão de mensagem reconhecido pelo texto',
    'print_conversa_ocr': 'Captura de conversa identificada',
    'conflito_exif_mensagem': 'Foto com EXIF de câmera em conflito com texto',
    'ocr_indisponivel_divergencia': 'OCR indisponível com divergência nas bordas',
    'conflito_rosto_mensagem': 'Rosto pequeno em conflito com mensagem',
    'clip:foto_animal': 'Foto de animal ou pet',
    'clip:foto_planta': 'Foto de planta ou natureza',
    'clip:foto_paisagem': 'Foto de paisagem ou praia',
    'clip:foto_comida': 'Foto de comida ou bebida',
    'clip:foto_pessoa_costas': 'Foto de pessoa de costas ou perfil',
    'clip:foto_cena_real': 'Fotografia de cena real',
    'clip:documento_papel': 'Foto de documento ou receita em papel',
    'clip:comprovante_fiscal': 'Comprovante ou nota fiscal',
    'clip:foto_tela_email': 'Foto de tela com e-mail ou documento',
    'clip:print_tela': 'Captura de tela de aplicativo',
    'clip:cartao_mensagem': 'Cartão de mensagem ou saudação',
    'clip:cartao_paisagem': 'Mensagem sobre paisagem',
    'clip:arte_ou_meme': 'Arte gráfica ou meme com texto',
    'exif_foto_provavel:foto_animal': 'Foto de câmera (animal com baixa confiança)',
    'exif_foto_provavel:foto_planta': 'Foto de câmera (planta com baixa confiança)',
    'exif_foto_provavel:foto_paisagem': 'Foto de câmera (paisagem com baixa confiança)',
    'exif_foto_provavel:foto_comida': 'Foto de câmera (comida com baixa confiança)',
    'exif_foto_provavel:foto_pessoa_costas': 'Foto de câmera (pessoa de costas com baixa confiança)',
    'exif_foto_provavel:foto_cena_real': 'Foto de câmera (cena real com baixa confiança)',
}

UNCERTAIN_LABELS_PT = {
    'foto_animal': 'Parece uma foto de animal, mas a confiança foi baixa',
    'foto_planta': 'Parece uma foto de planta, mas a confiança foi baixa',
    'foto_paisagem': 'Parece uma foto de paisagem, mas a confiança foi baixa',
    'foto_comida': 'Parece uma foto de comida, mas a confiança foi baixa',
    'foto_pessoa_costas': 'Parece uma pessoa de costas, mas a confiança foi baixa',
    'foto_cena_real': 'Parece uma foto real, mas a confiança foi baixa',
    'cartao_mensagem': 'Parece cartão de mensagem, mas a confiança foi baixa',
    'cartao_paisagem': 'Parece mensagem sobre paisagem, mas a confiança foi baixa',
    'arte_ou_meme': 'Parece arte ou meme, mas a confiança foi baixa',
    'print_tela': 'Parece captura de tela, mas a confiança foi baixa',
    'comprovante_doc': 'Parece documento ou comprovante, mas a confiança foi baixa',
}

# Evita falsos erros com panoramas muito grandes.
Image.MAX_IMAGE_PIXELS = 250_000_000


def humanize_reason(reason: str) -> str:
    if not reason:
        return ''
    if reason in REASON_LABELS_PT:
        return REASON_LABELS_PT[reason]
    if reason.startswith('clip_incerto:'):
        sub = reason.split(':', 1)[1]
        if sub in UNCERTAIN_LABELS_PT:
            return UNCERTAIN_LABELS_PT[sub]
        base = REASON_LABELS_PT.get(f'clip:{sub}', sub.replace('_', ' '))
        return f'Dúvida ({base})'
    if reason.startswith('exif_foto_provavel:'):
        sub = reason.split(':', 1)[1]
        return f'Foto de câmera ({sub.replace("_", " ")})'
    if reason.startswith('manual ('):
        return f'Ajuste manual {reason[7:]}'
    return reason.replace('_', ' ')


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def detector():
    model = Path(__file__).with_name('model.onnx')
    if not model.exists():
        print('Baixando detector Buffalo_L (17 MB)...')
        with urllib.request.urlopen(URL, timeout=120) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != SHA:
            raise ValueError('Download inválido.')
        model.write_bytes(data)
    if hashlib.sha256(model.read_bytes()).hexdigest() != SHA:
        raise ValueError('Modelo inválido. Confira model.onnx.')
    opts = ort.SessionOptions()
    opts.enable_mem_pattern = False
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.log_severity_level = 3  # Silencia warnings cosméticos do DirectML.
    for provider in ('DmlExecutionProvider', 'CPUExecutionProvider'):
        if provider not in ort.get_available_providers():
            continue
        try:
            session = ort.InferenceSession(str(model), opts, providers=[provider])
            detect(session, Image.new('RGB', (640, 640)))
            print('Provedor ativo:', session.get_providers()[0])
            return session
        except Exception as exc:
            print(provider, exc)
    raise RuntimeError('Falha ao iniciar detector.')


def detect(session, photo, min_score=0.25):
    """Retorna (max_score, max_area_ratio, max_side_ratio) para rostos detectados."""
    w, h = photo.size
    scale = 640 / max(w, h)
    thumb_w = max(1, round(w * scale))
    thumb_h = max(1, round(h * scale))
    thumb = photo.resize((thumb_w, thumb_h), Image.Resampling.BILINEAR)
    arr = np.zeros((640, 640, 3), np.float32)
    arr[:thumb_h, :thumb_w] = np.asarray(thumb)
    blob = ((arr - 127.5) / 128).transpose(2, 0, 1)[None]
    outputs = session.run(None, {session.get_inputs()[0].name: blob})

    score_maps = {a.shape[0]: a.reshape(-1) for a in outputs if a.shape[-1] == 1}
    bbox_maps = {a.shape[0]: a for a in outputs if a.shape[-1] == 4}
    if set(score_maps) != set(STRIDE_BY_COUNT):
        raise ValueError('Saídas incompatíveis do modelo.')

    best_score = 0.0
    max_area_ratio = 0.0
    max_side_ratio = 0.0
    thumb_area = float(thumb_w * thumb_h)
    thumb_min_side = float(min(thumb_w, thumb_h))

    for count, stride in STRIDE_BY_COUNT.items():
        scores = score_maps[count]
        layer_max = float(scores.max())
        if not 0.0 <= layer_max <= 1.0:
            raise ValueError('Resultado inválido')
        if layer_max > best_score:
            best_score = layer_max

        if count in bbox_maps:
            mask = scores >= min_score
            if np.any(mask):
                boxes = bbox_maps[count][mask]
                widths = np.clip((boxes[:, 0] + boxes[:, 2]) * stride, 0.0, float(thumb_w))
                heights = np.clip((boxes[:, 1] + boxes[:, 3]) * stride, 0.0, float(thumb_h))
                areas = (widths * heights) / thumb_area
                sides = np.minimum(widths, heights) / thumb_min_side
                max_area_ratio = max(max_area_ratio, float(areas.max()))
                max_side_ratio = max(max_side_ratio, float(sides.max()))

    return best_score, max_area_ratio, max_side_ratio


def score(session, photo):
    """Compatibilidade: retorna apenas o maior score facial."""
    return detect(session, photo)[0]


def has_camera_exif(im) -> bool:
    try:
        exif = im.getexif()
        return bool(exif and (exif.get(271) or exif.get(272)))
    except Exception:
        return False


def looks_like_screenshot(path, im, w, h):
    """Heurística conservadora para identificar prováveis prints de tela."""
    name = path.name.lower()
    if name.startswith(SCREENSHOT_PREFIXES):
        return True
    if path.suffix.lower() == '.png':
        if not has_camera_exif(im):
            aspect = max(w, h) / max(1, min(w, h))
            if aspect >= 1.75:
                return True
    return False


def _save_thumbnail(photo: Image.Image, dest: Path, max_size: int = 240):
    thumb = photo.copy()
    thumb.thumbnail((max_size, max_size), Image.Resampling.BILINEAR)
    dest.parent.mkdir(parents=True, exist_ok=True)
    thumb.save(dest, format='JPEG', quality=78, optimize=True)


def analyze_photo(
    session,
    path,
    clip=None,
    ocr=None,
    zoom_threshold=0.40,
    thumb_path=None,
    compute_hash=False,
):
    """Extrator unificado de sinais (Buffalo_L + CLIP dupla vista + OCR derivado + identidade)."""
    path = Path(path)
    st = path.stat()
    identity = {
        'file_size': st.st_size,
        'file_mtime_ns': st.st_mtime_ns,
        'file_sha256': file_sha256(path) if compute_hash else None,
    }

    with Image.open(path) as im:
        n_frames = getattr(im, 'n_frames', 1)
        if n_frames > 1:
            if thumb_path is not None:
                _save_thumbnail(im.convert('RGB'), thumb_path)
            return {
                **identity,
                'n_frames': n_frames,
                'width': im.width,
                'height': im.height,
                'has_camera_exif': False,
                'is_screenshot': False,
                'face_score': 0.0,
                'face_area': 0.0,
                'face_side': 0.0,
                'clip': None,
                'ocr': None,
            }
        cam_exif = has_camera_exif(im)
        photo = ImageOps.exif_transpose(im).convert('RGB')
        w, h = photo.size
        is_screenshot = looks_like_screenshot(path, im, w, h)

    if thumb_path is not None:
        _save_thumbnail(photo, thumb_path)

    best_score, area_ratio, side_ratio = detect(session, photo, min_score=0.25)

    if best_score < zoom_threshold and max(w, h) > 1000:
        crop_w = w * 3 // 5
        crop_h = h * 3 // 5
        area_scale = (crop_w * crop_h) / float(w * h)
        side_scale = min(crop_w, crop_h) / float(min(w, h))
        for x in (0, w * 2 // 5):
            for y in (0, h * 2 // 5):
                cs, ca, cside = detect(
                    session,
                    photo.crop((x, y, x + crop_w, y + crop_h)),
                    min_score=0.25,
                )
                if cs > best_score:
                    best_score = cs
                area_ratio = max(area_ratio, ca * area_scale)
                side_ratio = max(side_ratio, cside * side_scale)
                if best_score >= 0.65:
                    break
            if best_score >= 0.65:
                break

    # Rosto protegido não precisa rodar CLIP nem OCR (preservação + velocidade).
    is_protected_face = (
        best_score >= 0.65
        and not (is_screenshot and area_ratio < 0.04)
        and not (area_ratio < 0.003 and side_ratio < 0.05)
    )

    clip_raw = None
    ocr_raw = None
    if is_protected_face:
        ocr_status = 'skipped_protected' if ocr is not None else 'off'
    else:
        if clip is not None:
            if hasattr(clip, 'analyze_image'):
                clip_raw = clip.analyze_image(photo, is_screenshot_hint=is_screenshot)
            else:
                cg, cr, cs = clip.classify_image(photo, is_screenshot_hint=is_screenshot)
                clip_raw = {
                    'p_photo': cs if cg == 'Fotos_Outros' else round(1.0 - cs, 5),
                    'p_nonphoto': cs if cg != 'Fotos_Outros' else round(1.0 - cs, 5),
                    'p_doc': cs if cg == 'Documentos' else 0.0,
                    'p_print': cs if cg == 'Prints_Mensagens' else 0.0,
                    'top_photo_label': cr.replace('clip:', ''),
                    'top_s1_label': cr.replace('clip_incerto:', '').replace('clip:', ''),
                    'top_doc_label': cr.replace('clip:', ''),
                    'top_print_label': cr.replace('clip:', ''),
                    'center_p_photo': cs if cg == 'Fotos_Outros' else round(1.0 - cs, 5),
                    'full_p_photo': cs if cg == 'Fotos_Outros' else round(1.0 - cs, 5),
                    'full_p_nonphoto': cs if cg != 'Fotos_Outros' else round(1.0 - cs, 5),
                    'full_p_print': cs if cg == 'Prints_Mensagens' else 0.0,
                    'view_divergence': 0.0,
                }

        if ocr is None:
            ocr_status = 'off'
        else:
            should_run_ocr = (
                clip_raw is None
                or clip_raw['p_photo'] < 0.88
                or clip_raw.get('view_divergence', 0.0) >= 0.06
                or clip_raw.get('full_p_nonphoto', 0.0) >= 0.25
            )
            if should_run_ocr:
                ocr_raw = ocr.analyze(photo)
                ocr_status = 'ok' if (ocr_raw.get('available') and not ocr_raw.get('error')) else 'unavailable'
            else:
                ocr_status = 'skipped_clean'

    return {
        **identity,
        'n_frames': 1,
        'width': w,
        'height': h,
        'has_camera_exif': cam_exif,
        'is_screenshot': is_screenshot,
        'face_score': round(float(best_score), 5),
        'face_area': round(float(area_ratio), 5),
        'face_side': round(float(side_ratio), 5),
        'clip': clip_raw,
        'ocr': ocr_raw,
        'ocr_status': ocr_status,
    }


def classify_from_analysis(
    raw: dict,
    face_threshold: float = 0.65,
    review_threshold: float = 0.40,
    clip_threshold: float = 0.60,
    doc_threshold: float = 0.55,
    use_clip: bool = True,
    exif_photo_preserve: bool = True,
):
    """Motor único de decisão (Seção 1.3 da spec) — usado por CLI e Painel Web."""
    if raw is None:
        return 'Revisar', 'erro_leitura', 0.0, 0.0
    if raw.get('n_frames', 1) > 1:
        return 'Revisar', 'multiquadro', 0.0, 0.0

    w = raw['width']
    h = raw['height']
    is_screenshot = raw.get('is_screenshot', False)
    cam_exif = raw.get('has_camera_exif', False)
    best_score = raw['face_score']
    area_ratio = raw['face_area']
    side_ratio = raw['face_side']

    if min(w, h) < 160 and best_score < face_threshold:
        return 'Revisar', 'imagem_pequena', best_score, area_ratio

    # 1. Proteção prioritária de rostos confiáveis.
    stage1_reason = None
    if best_score >= face_threshold:
        if is_screenshot and area_ratio < 0.04:
            stage1_reason = 'print_com_rosto'
        elif area_ratio < 0.003 and side_ratio < 0.05:
            stage1_reason = 'rosto_muito_pequeno'
        else:
            return 'Com_Rosto', 'rosto_ok', best_score, area_ratio
    elif best_score >= review_threshold and area_ratio >= 0.0015:
        stage1_reason = 'score_intermediario'

    # 2. CLIP ausente ou desligado -> Revisar (nunca promove Sem_Rosto a Prints_Mensagens).
    clip_raw = raw.get('clip') if use_clip else None
    if clip_raw is None:
        return 'Revisar', stage1_reason or 'clip_desligado', best_score, area_ratio

    ocr_raw = raw.get('ocr') or {}
    ocr_ok = bool(ocr_raw.get('available')) and bool(ocr_raw.get('ran'))
    ocr_failed = bool(ocr_raw) and (not ocr_raw.get('available', True) or bool(ocr_raw.get('error')))
    greeting_hits = int(ocr_raw.get('greeting_hits', 0)) if ocr_ok else 0
    doc_hits = int(ocr_raw.get('document_hits', 0)) if ocr_ok else 0
    chat_ui_hits = int(ocr_raw.get('chat_ui_hits', 0)) if ocr_ok else 0
    overlay_comp = bool(ocr_raw.get('overlay_composition', False)) if ocr_ok else False
    edge_text = bool(ocr_raw.get('edge_text', False)) if ocr_ok else False

    from clip_classifier import classify_clip_scores

    clip_group, clip_reason, clip_conf = classify_clip_scores(
        clip_raw,
        confidence_threshold=clip_threshold,
        doc_threshold=doc_threshold,
    )

    p_doc = clip_raw.get('p_doc', 0.0)
    p_nonphoto = clip_raw.get('p_nonphoto', 0.0)
    full_p_nonphoto = clip_raw.get('full_p_nonphoto', p_nonphoto)
    view_div = clip_raw.get('view_divergence', 0.0)

    # 3. Proteção documental forte (OCR ou CLIP).
    if doc_hits >= 1 and greeting_hits == 0:
        return 'Documentos', 'ocr_documento', max(p_doc, 0.75), area_ratio
    if doc_hits >= 1 and greeting_hits >= 1:
        return 'Revisar', 'conflito_doc_mensagem', max(p_doc, clip_conf), area_ratio
    if clip_group == 'Documentos':
        return 'Documentos', clip_reason, clip_conf, area_ratio

    # 4. Recuperação de cartões/mensagens sobre paisagem via OCR + vista inteira.
    if greeting_hits >= 1:
        confirmed_card = overlay_comp or edge_text or full_p_nonphoto >= 0.42
        if confirmed_card:
            if stage1_reason == 'rosto_muito_pequeno':
                return 'Revisar', 'conflito_rosto_mensagem', clip_conf, area_ratio
            if cam_exif and not overlay_comp:
                return 'Revisar', 'conflito_exif_mensagem', clip_conf, area_ratio
            reason_code = 'saudacao_sobre_paisagem' if clip_group == 'Fotos_Outros' else 'cartao_mensagem_ocr'
            return 'Prints_Mensagens', reason_code, max(clip_conf, full_p_nonphoto), area_ratio
        return 'Revisar', 'cartao_mensagem_ocr', clip_conf, area_ratio

    # 5. Captura de conversa com UI reconhecida.
    if chat_ui_hits >= 1 and p_nonphoto >= 0.45 and doc_hits == 0:
        if stage1_reason == 'rosto_muito_pequeno':
            return 'Revisar', 'conflito_rosto_mensagem', clip_conf, area_ratio
        return 'Prints_Mensagens', 'print_conversa_ocr', max(clip_conf, p_nonphoto), area_ratio

    # 6. Decisão CLIP quando Prints_Mensagens.
    if clip_group == 'Prints_Mensagens':
        if stage1_reason == 'rosto_muito_pequeno':
            return 'Revisar', 'conflito_rosto_mensagem', clip_conf, area_ratio
        if cam_exif and not overlay_comp and not is_screenshot:
            return 'Revisar', 'conflito_exif_mensagem', clip_conf, area_ratio
        return 'Prints_Mensagens', clip_reason, clip_conf, area_ratio

    # 7. Decisão CLIP quando Fotos_Outros.
    if clip_group == 'Fotos_Outros':
        if ocr_failed and view_div >= 0.12:
            return 'Revisar', 'ocr_indisponivel_divergencia', clip_conf, area_ratio
        if overlay_comp and full_p_nonphoto >= 0.48 and not cam_exif:
            return 'Revisar', 'duvida_doc_ou_mensagem', full_p_nonphoto, area_ratio
        return 'Fotos_Outros', clip_reason, clip_conf, area_ratio

    # 8. Regra Fase 6 (preservação de incerteza visual com EXIF de câmera — nunca promove a mensagem).
    if (
        exif_photo_preserve
        and clip_group == 'Revisar'
        and clip_reason.startswith('clip_incerto:foto_')
        and cam_exif
        and not is_screenshot
        and clip_raw.get('p_photo', 0.0) >= 0.50
        and greeting_hits == 0
        and doc_hits == 0
        and chat_ui_hits == 0
        and not overlay_comp
        and stage1_reason not in ('rosto_muito_pequeno', 'print_com_rosto')
    ):
        sub_label = clip_reason.split(':', 1)[1]
        return 'Fotos_Outros', f'exif_foto_provavel:{sub_label}', clip_raw['p_photo'], area_ratio

    return 'Revisar', clip_reason, clip_conf, area_ratio


def classify(
    session,
    path,
    face_threshold=0.65,
    review_threshold=0.40,
    clip=None,
    ocr=None,
    clip_threshold=0.60,
    doc_threshold=0.55,
):
    """Classifica uma imagem usando o mesmo extrator e motor único do painel."""
    raw = analyze_photo(
        session,
        path,
        clip=clip,
        ocr=ocr,
        zoom_threshold=review_threshold,
    )
    return classify_from_analysis(
        raw,
        face_threshold=face_threshold,
        review_threshold=review_threshold,
        clip_threshold=clip_threshold,
        doc_threshold=doc_threshold,
        use_clip=clip is not None,
    )


def _safe_relocate(src: Path, dst: Path, move: bool = True, expected_sha256: str | None = None):
    """Move ou copia sem sobrescrever; entre volumes valida SHA-256 antes de remover origem."""
    if dst.exists() or dst.is_symlink():
        raise FileExistsError(f'Destino já existe: {dst}')
    dst.parent.mkdir(parents=True, exist_ok=True)

    before = src.stat()
    src_hash = expected_sha256 or file_sha256(src)

    if not move:
        with src.open('rb') as fsrc, dst.open('xb') as fdst:
            shutil.copyfileobj(fsrc, fdst)
        if dst.stat().st_size != before.st_size:
            dst.unlink(missing_ok=True)
            raise IOError('Tamanho divergente após cópia')
        return 'copiada', src_hash

    try:
        src.rename(dst)
        return 'movida', src_hash
    except OSError:
        # Volumes/mounts diferentes: cópia verificada por SHA-256 antes de remover origem.
        with src.open('rb') as fsrc, dst.open('xb') as fdst:
            shutil.copyfileobj(fsrc, fdst)
        dst_hash = file_sha256(dst)
        if dst.stat().st_size != before.st_size or dst_hash != src_hash:
            dst.unlink(missing_ok=True)
            raise IOError('Falha de integridade (SHA-256) na cópia entre volumes; origem preservada')
        src.unlink()
        return 'movida', src_hash


def _unique_flat_path(folder: Path, filename: str) -> Path:
    candidate = folder / filename
    if not candidate.exists():
        return candidate
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    idx = 2
    while True:
        candidate = folder / f'{stem}_{idx}{suffix}'
        if not candidate.exists():
            return candidate
        idx += 1


def _append_journal(journal_path: Path, entry: dict):
    with journal_path.open('a', encoding='utf-8') as jf:
        jf.write(json.dumps(entry, ensure_ascii=False) + '\n')
        jf.flush()


def execute_plan(
    root: Path,
    items: list,
    folder_map: dict,
    move: bool = True,
    preserve_subfolders: bool = True,
    out_dir: Path | None = None,
    progress_cb=None,
    stop_event=None,
):
    """Executa movimentação ou cópia segura com validação de integridade, parada limpa e diário."""
    root = Path(root).resolve()
    if out_dir is None:
        out = Path(tempfile.mkdtemp(prefix='Triagem_' + ('Final_' if move else 'Copia_'), dir=root.parent))
    else:
        out = Path(out_dir).resolve()
        if out == root or root in out.parents:
            raise ValueError('A pasta de saída não pode estar dentro da pasta de origem.')
        out.mkdir(parents=True, exist_ok=True)

    counts = Counter()
    bytes_moved = 0
    bytes_copied = 0
    stopped_early = False

    ts = time.strftime('%Y%m%d_%H%M%S')
    csv_path = out / 'registro.csv'
    if csv_path.exists():
        csv_path = out / f'registro_{ts}.csv'
    journal_path = out / (f'diario_{ts}.jsonl' if (out / 'diario.jsonl').exists() else 'diario.jsonl')

    total = len(items)
    seen_paths = set()

    with csv_path.open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f, delimiter=';')
        writer.writerow(['Origem', 'Categoria', 'Motivo', 'Score', 'Area_Rosto', 'Destino', 'Ação', 'SHA256'])
        for i, item in enumerate(items, 1):
            if stop_event is not None and stop_event.is_set():
                stopped_early = True
                break

            p = Path(item['path']).resolve()
            group = item['category']
            reason = item.get('reason', '')
            score_val = item.get('score', 0.0)
            area_val = item.get('face_area', 0.0)
            target_folder = (folder_map.get(group) or '').strip()
            dest_str = ''
            action = 'mantida'
            sha_hex = ''

            try:
                if root not in p.parents:
                    raise ValueError('Arquivo fora da pasta raiz analisada')
                if str(p) in seen_paths:
                    raise ValueError('Arquivo duplicado no plano')
                seen_paths.add(str(p))

                if target_folder:
                    # Impede path traversal no nome da subpasta de destino.
                    safe_folder = Path(target_folder)
                    if safe_folder.is_absolute() or '..' in safe_folder.parts:
                        raise ValueError(f'Nome de pasta de destino inválido: {target_folder}')

                    before = p.stat()
                    exp_size = item.get('file_size')
                    exp_mtime = item.get('file_mtime_ns')
                    exp_sha = item.get('file_sha256')
                    if exp_size is not None and before.st_size != exp_size:
                        raise ValueError('Arquivo alterado (tamanho divergiu) — reanalise antes de mover')
                    if exp_mtime is not None and before.st_mtime_ns != exp_mtime:
                        raise ValueError('Arquivo alterado (data divergiu) — reanalise antes de mover')
                    current_sha = file_sha256(p)
                    if exp_sha and current_sha != exp_sha:
                        raise ValueError('Arquivo alterado (SHA-256 divergiu) — reanalise antes de mover')

                    if preserve_subfolders:
                        rel = p.relative_to(root)
                        dest_path = out / safe_folder / rel
                    else:
                        dest_path = _unique_flat_path(out / safe_folder, p.name)

                    _append_journal(journal_path, {
                        'event': 'intent',
                        'ts': time.time(),
                        'src': str(p),
                        'dst': str(dest_path),
                        'move': move,
                        'sha256': current_sha,
                    })

                    action, sha_hex = _safe_relocate(p, dest_path, move=move, expected_sha256=current_sha)
                    dest_str = str(dest_path)
                    if move:
                        bytes_moved += before.st_size
                    else:
                        bytes_copied += before.st_size

                    _append_journal(journal_path, {
                        'event': 'done',
                        'ts': time.time(),
                        'src': str(p),
                        'dst': dest_str,
                        'action': action,
                        'sha256': sha_hex,
                    })
            except Exception as exc:
                group = 'Erro'
                reason = str(exc)
                action = f'Erro: {exc}'
                _append_journal(journal_path, {
                    'event': 'error',
                    'ts': time.time(),
                    'src': str(p),
                    'error': str(exc),
                })

            counts[target_folder or 'Mantidas' if group != 'Erro' else 'Erro'] += 1
            writer.writerow([
                str(p),
                group,
                reason,
                f'{float(score_val):.4f}',
                f'{float(area_val):.4f}',
                dest_str,
                action,
                sha_hex,
            ])
            f.flush()
            if progress_cb is not None:
                progress_cb(i, total, p.name, action)

    return {
        'out_dir': str(out),
        'csv_path': str(csv_path),
        'journal_path': str(journal_path),
        'counts': dict(counts),
        'bytes_moved': bytes_moved,
        'bytes_copied': bytes_copied,
        'stopped_early': stopped_early,
        'processed': sum(counts.values()),
        'total': total,
    }


def scan(root):
    """Lista arquivos de imagem compatíveis sem abortar se alguma subpasta falhar."""
    errors = []

    def on_error(err):
        errors.append(str(err))
        print(f'[Aviso] Não foi possível acessar: {err}')

    files = []
    for base, dirs, names in os.walk(root, onerror=on_error):
        folder = Path(base)
        dirs[:] = [
            d for d in dirs
            if not (folder / d).is_symlink() and not (folder / d).is_junction()
        ]
        for name in names:
            p = folder / name
            if p.suffix.lower() in EXT and not p.is_symlink():
                files.append(p)
    return files, errors


def _format_eta(seconds):
    if seconds < 60:
        return f'{seconds:.0f}s'
    mins, secs = divmod(int(seconds), 60)
    if mins < 60:
        return f'{mins}m{secs:02d}s'
    hours, mins = divmod(mins, 60)
    return f'{hours}h{mins:02d}m'


def run(
    root,
    files,
    move,
    session,
    keep_faces=False,
    keep_important=False,
    clean_messages_only=False,
    face_threshold=0.65,
    review_threshold=0.40,
    clip_threshold=0.60,
    doc_threshold=0.55,
    clip=None,
    ocr=None,
):
    out = Path(tempfile.mkdtemp(prefix='Triagem_' + ('Final_' if move else 'Teste_'), dir=root.parent))
    print('Saída:', out)
    counts = Counter()
    start = time.monotonic()
    total = len(files)
    interrupted = False

    with (out / 'registro.csv').open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f, delimiter=';')
        writer.writerow(['Origem', 'Categoria', 'Motivo', 'Score', 'Area_Rosto', 'Destino', 'Ação', 'SHA256'])
        try:
            for i, p in enumerate(files, 1):
                dest = ''
                reason = ''
                s_fmt = ''
                a_fmt = ''
                sha_hex = ''
                try:
                    before = p.stat()
                    group, reason, s, area = classify(
                        session,
                        p,
                        face_threshold=face_threshold,
                        review_threshold=review_threshold,
                        clip=clip,
                        ocr=ocr,
                        clip_threshold=clip_threshold,
                        doc_threshold=doc_threshold,
                    )
                    s_fmt = f'{s:.4f}'
                    a_fmt = f'{area:.4f}'
                    action = 'mantida'
                    if move and clean_messages_only and group != 'Prints_Mensagens':
                        should_relocate = False
                    elif move and keep_important and group in IMPORTANT_CATEGORIES:
                        should_relocate = False
                    elif move and keep_faces and group == 'Com_Rosto':
                        should_relocate = False
                    else:
                        should_relocate = True
                    if should_relocate:
                        dest_path = out / group / p.relative_to(root)
                        after = p.stat()
                        if before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size:
                            raise ValueError('Arquivo alterado durante leitura')
                        action, sha_hex = _safe_relocate(p, dest_path, move=move)
                        dest = str(dest_path)
                except Exception as exc:
                    group, reason, action = 'Erro', str(exc), f'Erro: {exc}'

                counts[group] += 1
                writer.writerow([str(p), group, reason, s_fmt, a_fmt, dest, action, sha_hex])
                f.flush()

                elapsed = max(0.001, time.monotonic() - start)
                rate = i / elapsed
                eta = _format_eta((total - i) / rate) if i < total else '0s'
                print(f'[{i}/{total} | {rate:.1f}/s | ETA {eta}] {group} ({reason}) {p.name} -> {action}')
        except KeyboardInterrupt:
            interrupted = True
            print('\nInterrompido pelo usuário. Registro parcial salvo em:', out / 'registro.csv')

    print('Resumo:', dict(counts))
    if interrupted:
        print('Você pode reverter o que já foi movido usando --desfazer com o registro.csv.')
    return out


def undo(csv_path):
    """Reverte arquivos movidos usando a mesma rotina segura (_safe_relocate) e valida SHA-256."""
    csv_file = Path(csv_path).resolve()
    if not csv_file.is_file():
        raise FileNotFoundError(f'Arquivo não encontrado: {csv_file}')

    restored = 0
    skipped = 0
    errors = 0
    touched_dirs = set()

    with csv_file.open('r', encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f, delimiter=';')
        rows = list(reader)

    for row in rows:
        if row.get('Ação') != 'movida':
            continue
        orig = Path(row['Origem'])
        dest = Path(row['Destino'])
        expected_sha = (row.get('SHA256') or '').strip() or None

        if not dest.exists():
            print(f'[Ignorado] Destino não existe mais: {dest}')
            skipped += 1
            continue
        if orig.exists() or orig.is_symlink():
            print(f'[Erro] Origem já existe, não sobrescrevendo: {orig}')
            errors += 1
            continue
        try:
            if expected_sha and file_sha256(dest) != expected_sha:
                raise ValueError('Arquivo no destino foi modificado após a movimentação; restauração bloqueada')
            _safe_relocate(dest, orig, move=True, expected_sha256=expected_sha)
            restored += 1
            touched_dirs.add(dest.parent)
        except Exception as exc:
            print(f'[Erro] Falha ao restaurar {dest} -> {orig}: {exc}')
            errors += 1

    # Remove subpastas vazias dentro da pasta de triagem (mantém registro.csv e diario.jsonl).
    triage_root = csv_file.parent
    for d in sorted(touched_dirs, key=lambda p: len(p.parts), reverse=True):
        cur = d
        while cur != triage_root and triage_root in cur.parents:
            try:
                cur.rmdir()
            except OSError:
                break
            cur = cur.parent

    print(f'Reversão concluída: {restored} restaurado(s), {skipped} ignorado(s), {errors} erro(s).')
    return {'restored': restored, 'skipped': skipped, 'errors': errors}


def _select_directory(title='Escolha a pasta de fotos'):
    from tkinter import Tk, filedialog

    app = Tk()
    app.withdraw()
    selected = filedialog.askdirectory(title=title, mustexist=True)
    app.destroy()
    return selected


def _select_csv(title='Escolha o arquivo registro.csv para desfazer'):
    from tkinter import Tk, filedialog

    app = Tk()
    app.withdraw()
    selected = filedialog.askopenfilename(
        title=title,
        filetypes=[('Registro CSV', '*.csv'), ('Todos os arquivos', '*.*')],
    )
    app.destroy()
    return selected


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description='Triagem de fotos com detecção facial (Buffalo_L), CLIP dupla vista e OCR local.'
    )
    parser.add_argument('--pasta', help='Pasta de fotos para processar (se omitido, abre seletor).')
    parser.add_argument('--mover', action='store_true', help='Move os arquivos para as pastas de triagem.')
    parser.add_argument(
        '--limpar-mensagens',
        action='store_true',
        help='Perfil Limpar mensagens: move apenas Prints_Mensagens e mantém todo o resto na origem.',
    )
    parser.add_argument(
        '--manter-rostos',
        action='store_true',
        help='No modo mover, mantém Com_Rosto na pasta original.',
    )
    parser.add_argument(
        '--manter-importantes',
        action='store_true',
        help='No modo mover, mantém Com_Rosto, Fotos_Outros e Documentos na origem e move apenas Prints_Mensagens e Revisar.',
    )
    parser.add_argument(
        '--amostra',
        type=int,
        default=100,
        help='Quantidade de fotos no modo teste (padrão: 100; 0 = todas).',
    )
    parser.add_argument('--threshold-rosto', type=float, default=0.65, help='Score mínimo para Com_Rosto.')
    parser.add_argument('--threshold-revisar', type=float, default=0.40, help='Score mínimo para Revisar.')
    parser.add_argument('--threshold-clip', type=float, default=0.60, help='Confiança mínima do CLIP (Estágio 2).')
    parser.add_argument('--threshold-doc', type=float, default=0.55, help='Corte mínimo para Documentos.')
    parser.add_argument('--sem-clip', action='store_true', help='Desativa o Estágio 2 (CLIP).')
    parser.add_argument('--ocr', action='store_true', help='Ativa leitura opcional de texto nas imagens (OCR local).')
    parser.add_argument('--sem-ocr', action='store_true', help='Mantido por compatibilidade (OCR já vem desligado por padrão).')
    parser.add_argument('--desfazer', metavar='REGISTRO_CSV', help='Reverte uma triagem a partir do registro.csv.')
    parser.add_argument('--sem-abrir', action='store_true', help='Não abre a pasta de saída no Explorer ao final.')
    args = parser.parse_args(argv)
    if args.ocr and args.sem_ocr:
        parser.error('Não use --ocr e --sem-ocr ao mesmo tempo.')
    return args


def main(argv=None):
    args = parse_args(argv)

    if args.desfazer:
        undo(args.desfazer)
        return

    interactive = args.pasta is None and not args.mover
    if interactive:
        print('=== Triagem de Fotos (ML) ===')
        print('[1] Teste (padrão): copia até 100 fotos sem alterar originais')
        print('[2] Limpar mensagens: move apenas Prints_Mensagens e mantém o restante na origem')
        print('[3] Mover tudo: organiza em pastas separadas (reversível via registro.csv)')
        print('[4] Desfazer: restaura arquivos a partir de um registro.csv')
        mode = input('Escolha uma opção [1/2/3/4] (Enter = 1): ').strip()
        if mode == '4':
            csv_selected = _select_csv()
            if not csv_selected:
                raise SystemExit('Cancelado.')
            undo(csv_selected)
            return
        if mode not in ('', '1', '2', '3'):
            raise SystemExit('Cancelado.')
        args.mover = mode in ('2', '3')
        args.limpar_mensagens = mode == '2'

    selected = args.pasta or _select_directory()
    if not selected:
        raise SystemExit
    root = Path(selected).resolve()
    if root == root.parent:
        raise SystemExit('Selecione uma pasta dentro da unidade.')

    files, scan_errors = scan(root)
    if not files:
        raise SystemExit('Nenhuma foto compatível encontrada.')

    print(f'{root}: {len(files)} foto(s) encontrada(s) incluindo subpastas.')
    if scan_errors:
        print(f'Aviso: {len(scan_errors)} erro(s) de leitura de pasta ignorado(s).')

    if interactive and args.mover:
        confirm = input('Confirme digitando MOVER para prosseguir: ').strip()
        if confirm != 'MOVER':
            raise SystemExit('Cancelado.')

    if not args.mover and args.amostra > 0:
        files = random.Random(42).sample(sorted(files), min(len(files), args.amostra))

    clip_model = None
    if not args.sem_clip:
        from clip_classifier import ClipClassifier

        clip_model = ClipClassifier(
            confidence_threshold=args.threshold_clip,
            doc_threshold=args.threshold_doc,
        )

    ocr_model = None
    if args.ocr:
        from ocr_signals import LocalOcrAnalyzer

        ocr_model = LocalOcrAnalyzer()
        if not ocr_model.available:
            raise SystemExit(
                'OCR opcional não instalado.\n'
                'Windows (preservando DirectML):\n'
                '  .venv\\Scripts\\python.exe -m pip install -r requirements-ocr.txt\n'
                '  .venv\\Scripts\\python.exe -m pip install --no-deps rapidocr-onnxruntime\n'
                'Debian/Linux:\n'
                '  .venv/bin/python -m pip install rapidocr-onnxruntime'
            )

    out = run(
        root,
        files,
        args.mover,
        detector(),
        keep_faces=args.manter_rostos,
        keep_important=args.manter_importantes,
        clean_messages_only=args.limpar_mensagens,
        face_threshold=args.threshold_rosto,
        review_threshold=args.threshold_revisar,
        clip_threshold=args.threshold_clip,
        doc_threshold=args.threshold_doc,
        clip=clip_model,
        ocr=ocr_model,
    )
    if not args.sem_abrir and os.name == 'nt':
        os.startfile(out)


if __name__ == '__main__':
    main()
