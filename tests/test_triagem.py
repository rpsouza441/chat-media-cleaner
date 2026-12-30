import csv
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import app_web
import ocr_signals
import triagem
from clip_classifier import classify_clip_scores


class TriagemPhase4Tests(unittest.TestCase):
    def _make_img(self, path: Path, size=(800, 600), fmt='JPEG', color=(120, 140, 160)):
        img = Image.new('RGB', size, color=color)
        img.save(path, format=fmt)
        return path

    def _base_raw(self, **overrides):
        raw = {
            'file_size': 1234,
            'file_mtime_ns': 999999,
            'file_sha256': 'abc',
            'n_frames': 1,
            'width': 1080,
            'height': 1440,
            'has_camera_exif': False,
            'is_screenshot': False,
            'face_score': 0.05,
            'face_area': 0.0,
            'face_side': 0.0,
            'clip': {
                'p_photo': 0.78,
                'p_nonphoto': 0.22,
                'p_doc': 0.15,
                'p_print': 0.85,
                'top_photo_label': 'foto_paisagem',
                'top_s1_label': 'foto_paisagem',
                'top_doc_label': 'documento_papel',
                'top_print_label': 'cartao_mensagem',
                'center_p_photo': 0.80,
                'full_p_photo': 0.76,
                'full_p_nonphoto': 0.24,
                'full_p_print': 0.80,
                'view_divergence': 0.04,
            },
            'ocr': {
                'available': True,
                'ran': True,
                'error': None,
                'box_count': 0,
                'word_count': 0,
                'text_area_ratio': 0.0,
                'edge_text': False,
                'greeting_hits': 0,
                'document_hits': 0,
                'chat_ui_hits': 0,
                'overlay_composition': False,
            },
        }
        raw.update(overrides)
        return raw

    def test_looks_like_screenshot_by_name_and_png_aspect(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shot_name = self._make_img(root / 'Screenshot_20260101.jpg', (1080, 1920), 'JPEG')
            shot_png = self._make_img(root / 'chat.png', (1080, 2340), 'PNG')
            normal_jpg = self._make_img(root / 'IMG_20260101.jpg', (1080, 1920), 'JPEG')

            with Image.open(shot_name) as im:
                self.assertTrue(triagem.looks_like_screenshot(shot_name, im, 1080, 1920))
            with Image.open(shot_png) as im:
                self.assertTrue(triagem.looks_like_screenshot(shot_png, im, 1080, 2340))
            with Image.open(normal_jpg) as im:
                self.assertFalse(triagem.looks_like_screenshot(normal_jpg, im, 1080, 1920))

    def test_ocr_ignores_camera_date_watermark_and_single_street_sign(self):
        # Data de câmera isolada + marca d'água -> 0 caixas relevantes.
        res_date = [
            ([[10, 900], [200, 900], [200, 940], [10, 940]], '24/12/2026 14:30', 0.98),
            ([[800, 900], [950, 900], [950, 940], [800, 940]], '@usuario', 0.95),
        ]
        sig = ocr_signals.extract_signals_from_ocr_result(res_date, 1000, 1000)
        self.assertEqual(sig['box_count'], 0)
        self.assertEqual(sig['greeting_hits'], 0)
        self.assertFalse(sig['overlay_composition'])

        # Placa de rua isolada ("PARE") -> não vira mensagem.
        res_sign = [([[400, 300], [500, 300], [500, 340], [400, 340]], 'PARE', 0.96)]
        sig_sign = ocr_signals.extract_signals_from_ocr_result(res_sign, 1000, 1000)
        self.assertEqual(sig_sign['greeting_hits'], 0)
        self.assertFalse(sig_sign['overlay_composition'])

    def test_landscape_clean_vs_greeting_top_center_bottom(self):
        # Paisagem limpa sem EXIF -> Fotos_Outros.
        clean = self._base_raw()
        cat, _, _, _ = triagem.classify_from_analysis(clean)
        self.assertEqual(cat, 'Fotos_Outros')

        # Mesma paisagem com "Bom dia!" destacado no topo, centro ou rodapé -> Prints_Mensagens.
        for pos, y1, y2 in [('topo', 40, 140), ('centro', 440, 560), ('rodape', 840, 950)]:
            ocr_res = [
                ([[120, y1], [880, y1], [880, y2], [120, y2]], 'Bom dia! Que Deus abençoe seu dia', 0.97),
            ]
            sig = ocr_signals.extract_signals_from_ocr_result(ocr_res, 1000, 1000)
            card = self._base_raw(ocr=sig)
            cat, reason, _, _ = triagem.classify_from_analysis(card)
            self.assertEqual(cat, 'Prints_Mensagens', f'Falhou para posição {pos}')
            self.assertEqual(reason, 'saudacao_sobre_paisagem')

    def test_reliable_face_protected_even_with_text_background(self):
        ocr_sig = ocr_signals.extract_signals_from_ocr_result(
            [([[100, 50], [900, 50], [900, 180], [100, 180]], 'Bom dia abençoado!', 0.98)],
            1000,
            1000,
        )
        raw = self._base_raw(face_score=0.91, face_area=0.14, face_side=0.36, ocr=ocr_sig)
        cat, reason, _, _ = triagem.classify_from_analysis(raw)
        self.assertEqual((cat, reason), ('Com_Rosto', 'rosto_ok'))

    def test_document_protection_and_doc_vs_message_borderline(self):
        # Comprovante em captura -> Documentos.
        doc_ocr = ocr_signals.extract_signals_from_ocr_result(
            [([[50, 50], [700, 50], [700, 150], [50, 150]], 'COMPROVANTE DE TRANSFERENCIA PIX CPF', 0.96)],
            1000,
            1000,
        )
        raw_doc = self._base_raw(is_screenshot=True, ocr=doc_ocr)
        cat, reason, _, _ = triagem.classify_from_analysis(raw_doc)
        self.assertEqual((cat, reason), ('Documentos', 'ocr_documento'))

        # Caso documental 0.54 contra mensagem 0.46 -> Revisar (nunca Prints_Mensagens).
        clip_border = {
            'p_photo': 0.25, 'p_nonphoto': 0.75, 'p_doc': 0.54, 'p_print': 0.46,
            'top_photo_label': 'foto_cena_real', 'top_s1_label': 'comprovante_doc',
            'top_doc_label': 'comprovante_fiscal', 'top_print_label': 'print_tela',
        }
        cat2, reason2, _ = classify_clip_scores(clip_border, confidence_threshold=0.60, doc_threshold=0.55)
        self.assertEqual((cat2, reason2), ('Revisar', 'duvida_doc_ou_mensagem'))

    def test_clip_disabled_and_ocr_unavailable_never_promote_to_message(self):
        raw = self._base_raw()
        cat, reason, _, _ = triagem.classify_from_analysis(raw, use_clip=False)
        self.assertEqual((cat, reason), ('Revisar', 'clip_desligado'))

        # OCR indisponível + divergência entre vista central e inteira -> Revisar.
        clip_div = dict(raw['clip'], view_divergence=0.18)
        raw_no_ocr = self._base_raw(
            clip=clip_div,
            ocr=ocr_signals.unavailable_ocr_signals('modelo ausente', ran=False),
        )
        cat2, reason2, _, _ = triagem.classify_from_analysis(raw_no_ocr)
        self.assertEqual((cat2, reason2), ('Revisar', 'ocr_indisponivel_divergencia'))

    def test_cli_and_web_server_reclassify_equivalence(self):
        raw = self._base_raw()
        cli_cat, cli_reason, _, _ = triagem.classify_from_analysis(raw, clip_threshold=0.60)
        sess = {
            'schema_version': triagem.SCHEMA_VERSION,
            'ocr_available': True,
            'overrides': {},
            'items': [{'id': 0, 'name': 'praia.jpg', 'rel': 'praia.jpg', 'thumb': None, 'raw': raw}],
        }
        web_res = app_web.reclassify_session_items(sess, {'clip_threshold': 0.60, 'use_clip': True})
        self.assertEqual(web_res['items'][0]['category'], cli_cat)
        self.assertEqual(web_res['items'][0]['reason'], cli_reason)

    def test_safe_execute_integrity_stop_journal_and_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / 'Galeria'
            out_dir = base / 'SaidaLimpeza'
            src.mkdir()

            f_ok = self._make_img(src / 'bomdia1.jpg', color=(10, 20, 30))
            f_changed = self._make_img(src / 'bomdia2.jpg', color=(40, 50, 60))
            f_stop = self._make_img(src / 'bomdia3.jpg', color=(70, 80, 90))
            f_keep = self._make_img(src / 'foto_familia.jpg', color=(100, 110, 120))

            items = []
            for p, cat in [
                (f_ok, 'Prints_Mensagens'),
                (f_changed, 'Prints_Mensagens'),
                (f_stop, 'Prints_Mensagens'),
                (f_keep, 'Com_Rosto'),
            ]:
                st = p.stat()
                items.append({
                    'path': str(p),
                    'category': cat,
                    'reason': 'saudacao_sobre_paisagem' if cat == 'Prints_Mensagens' else 'rosto_ok',
                    'score': 0.85,
                    'face_area': 0.0,
                    'file_size': st.st_size,
                    'file_mtime_ns': st.st_mtime_ns,
                    'file_sha256': triagem.file_sha256(p),
                })

            # Altera f_changed antes da execução -> deve ser bloqueado sem mover.
            self._make_img(f_changed, color=(200, 200, 200))

            # Impede saída dentro da origem.
            with self.assertRaises(ValueError):
                triagem.execute_plan(src, items, triagem.PROFILE_CLEAN_MESSAGES, move=True, out_dir=src / 'sub')

            # Testa botão Parar após o 2º item (f_stop não deve ser processado).
            stop_ev = threading.Event()

            def on_prog(done, _total, _name, _action):
                if done >= 2:
                    stop_ev.set()

            res = triagem.execute_plan(
                src,
                items,
                triagem.PROFILE_CLEAN_MESSAGES,
                move=True,
                out_dir=out_dir,
                progress_cb=on_prog,
                stop_event=stop_ev,
            )
            self.assertTrue(res['stopped_early'])
            self.assertFalse(f_ok.exists())
            self.assertTrue((out_dir / 'Prints_Mensagens' / 'bomdia1.jpg').is_file())
            self.assertTrue(f_changed.is_file())  # bloqueado por divergência
            self.assertTrue(f_stop.is_file())     # não iniciado por causa do stop
            self.assertTrue(f_keep.is_file())     # mantida na origem
            self.assertTrue(Path(res['journal_path']).is_file())

            # Desfazer restaura bomdia1.jpg com verificação SHA-256.
            undo_res = triagem.undo(res['csv_path'])
            self.assertEqual(undo_res, {'restored': 1, 'skipped': 0, 'errors': 0})
            self.assertTrue(f_ok.is_file())

    def test_phase5_ocr_default_off_legacy_config_and_cli_flags(self):
        # 1. Config legada com use_ocr=True deve abrir sempre com use_ocr=False preservando outros ajustes.
        with tempfile.TemporaryDirectory() as tmp:
            fake_cfg = Path(tmp) / 'config.json'
            fake_cfg.write_text(json.dumps({
                'use_ocr': True,
                'clip_threshold': 0.62,
                'preserve_subfolders': False,
            }), encoding='utf-8')
            with mock.patch.object(app_web, 'CONFIG_PATH', fake_cfg):
                loaded = app_web.load_config()
                self.assertFalse(loaded['use_ocr'])
                self.assertAlmostEqual(loaded['clip_threshold'], 0.62)
                self.assertFalse(loaded['preserve_subfolders'])

        # 2. CLI: padrão sem OCR, --ocr liga, --ocr + --sem-ocr rejeita conflito.
        a_default = triagem.parse_args(['--pasta', 'X'])
        self.assertFalse(a_default.ocr)
        a_on = triagem.parse_args(['--pasta', 'X', '--ocr'])
        self.assertTrue(a_on.ocr)
        with self.assertRaises(SystemExit):
            triagem.parse_args(['--pasta', 'X', '--ocr', '--sem-ocr'])

    def test_phase5_fast_mode_never_initializes_ocr_and_missing_dep_fails_cleanly(self):
        state = app_web.AppState()
        state.face_session = mock.Mock()
        state.clip_model = mock.Mock()

        # Garante que ensure_models(use_ocr=False) NUNCA inicializa LocalOcrAnalyzer.
        with mock.patch('ocr_signals.LocalOcrAnalyzer', side_effect=AssertionError('OCR nao deveria ser inicializado!')):
            state.ensure_models(use_clip=True, use_ocr=False)
            self.assertIsNone(state.ocr_model)

        # Rejeita use_ocr não-booleano.
        with self.assertRaises(ValueError):
            state.start_analysis(tempfile.gettempdir(), 0, True, use_ocr='true')

        # Quando OCR é solicitado mas o pacote está ausente, erro estruturado com ocr_missing=True.
        with mock.patch.object(app_web, 'is_ocr_package_installed', return_value=False):
            with self.assertRaises(ValueError) as ctx:
                state.start_analysis(tempfile.gettempdir(), 0, True, use_ocr=True)
            self.assertTrue(getattr(ctx.exception, 'ocr_missing', False))

    def test_phase5_consecutive_analyses_ocr_on_then_off_does_not_reuse_ocr(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'Fotos'
            cache = Path(tmp) / 'cache'
            root.mkdir()
            img_path = self._make_img(root / 'foto.jpg')

            state = app_web.AppState()
            state.face_session = mock.Mock()
            state.clip_model = mock.Mock()
            fake_ocr = mock.Mock()
            fake_ocr.available = True
            state.ocr_model = fake_ocr

            seen_ocr_args = []

            def fake_analyze(_face, _p, clip=None, ocr=None, **_kw):
                seen_ocr_args.append(ocr)
                return self._base_raw(ocr=None if ocr is None else {'available': True, 'ran': True, 'greeting_hits': 0})

            with mock.patch.object(app_web, 'CACHE_DIR', cache), \
                 mock.patch.object(triagem, 'analyze_photo', side_effect=fake_analyze):
                state._run_analysis_worker('s1', root, 0, True, True)
                state._run_analysis_worker('s2', root, 0, True, False)

            self.assertIs(seen_ocr_args[0], fake_ocr)
            self.assertIsNone(seen_ocr_args[1])
            s2_data = json.loads((cache / 's2' / 'sessao.json').read_text(encoding='utf-8'))
            self.assertFalse(s2_data['use_ocr'])
            self.assertEqual(app_web.session_mode_label(s2_data), 'Análise rápida')

    def test_phase6_exif_photo_preserve_rule_and_human_reasons(self):
        # 1. clip_incerto:foto_planta com EXIF de câmera e p_photo >= 0.50 -> Fotos_Outros.
        clip_uncertain_plant = {
            'p_photo': 0.54, 'p_nonphoto': 0.46, 'p_doc': 0.2, 'p_print': 0.8,
            'top_photo_label': 'foto_planta', 'top_s1_label': 'foto_planta',
            'top_doc_label': 'documento_papel', 'top_print_label': 'cartao_mensagem',
            'center_p_photo': 0.55, 'full_p_photo': 0.53, 'full_p_nonphoto': 0.47,
            'full_p_print': 0.8, 'view_divergence': 0.02,
        }
        raw_exif = self._base_raw(has_camera_exif=True, is_screenshot=False, clip=clip_uncertain_plant)
        cat, reason, _, _ = triagem.classify_from_analysis(raw_exif, exif_photo_preserve=True)
        self.assertEqual((cat, reason), ('Fotos_Outros', 'exif_foto_provavel:foto_planta'))

        # Sem a regra 6.0 (ou sem EXIF) -> permanece em Revisar com motivo completo em português.
        raw_no_exif = self._base_raw(has_camera_exif=False, is_screenshot=False, clip=clip_uncertain_plant)
        cat2, reason2, _, _ = triagem.classify_from_analysis(raw_no_exif, exif_photo_preserve=True)
        self.assertEqual((cat2, reason2), ('Revisar', 'clip_incerto:foto_planta'))
        self.assertEqual(triagem.humanize_reason(reason2), 'Parece uma foto de planta, mas a confiança foi baixa')

        # Dúvida de cartão ou documento NUNCA é promovida pela regra 6.0.
        clip_uncertain_card = dict(clip_uncertain_plant, top_s1_label='cartao_mensagem')
        raw_card = self._base_raw(has_camera_exif=True, clip=clip_uncertain_card)
        cat3, _, _, _ = triagem.classify_from_analysis(raw_card, exif_photo_preserve=True)
        self.assertEqual(cat3, 'Revisar')

    def test_phase6_streaming_session_cache_and_disconnect_handling(self):
        import socket
        import urllib.request

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cache = base / 'cache'
            sid = 'test_stream_sess'
            sess_dir = cache / sid
            sess_dir.mkdir(parents=True)
            img_path = base / 'grande.jpg'
            # Cria imagem sintética ~300 KB para exercitar múltiplos chunks de 64 KB.
            img = Image.new('RGB', (1600, 1200), color=(90, 120, 150))
            img.save(img_path, format='JPEG', quality=95)
            # Anexa padding inofensivo após EOI para garantir > 200 KB em blocos.
            with img_path.open('ab') as f:
                f.write(b'\x00' * (256 * 1024))
            expected_size = img_path.stat().st_size

            sess_data = {
                'schema_version': triagem.SCHEMA_VERSION,
                'rules_version': triagem.RULES_VERSION,
                'session_id': sid,
                'root': str(base),
                'items': [{'id': 0, 'name': 'grande.jpg', 'rel': 'grande.jpg', 'path': str(img_path), 'raw': None}],
            }
            (sess_dir / 'sessao.json').write_text(json.dumps(sess_data), encoding='utf-8')

            with mock.patch.object(app_web, 'CACHE_DIR', cache):
                app_web.SESSION_CACHE.invalidate(sid)
                srv = app_web.ExclusiveThreadingHTTPServer(('127.0.0.1', 0), app_web.Handler)
                port = srv.server_address[1]
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    # 1. Pedido completo: verifica Content-Length, Server-Timing e tamanho exato.
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/image/{sid}/0', timeout=5) as r:
                        body = r.read()
                        self.assertEqual(len(body), expected_size)
                        self.assertEqual(int(r.headers['Content-Length']), expected_size)
                        self.assertIn('session;dur=', r.headers.get('Server-Timing', ''))

                    # 2. Desconexão abrupta do cliente durante envio -> servidor não quebra e próximo pedido funciona.
                    sock = socket.create_connection(('127.0.0.1', port), timeout=5)
                    sock.sendall(f'GET /image/{sid}/0 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n'.encode())
                    sock.recv(64)
                    sock.close()

                    # 3. Próximo pedido após desconexão funciona normalmente.
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/image/{sid}/0', timeout=5) as r2:
                        self.assertEqual(len(r2.read()), expected_size)

                    # 4. Arquivo inexistente retorna 404 (erro de leitura preservado).
                    img_path.unlink()
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(f'http://127.0.0.1:{port}/image/{sid}/0', timeout=5)
                    self.assertEqual(ctx.exception.code, 404)
                finally:
                    srv.shutdown()
                    srv.server_close()

    def test_phase6_reference_session_preserves_exact_720_message_ids(self):
        ref_env = os.environ.get('CHAT_MEDIA_CLEANER_REF_SESSION', '').strip()
        if not ref_env:
            self.skipTest('Variável CHAT_MEDIA_CLEANER_REF_SESSION não definida.')
        ref_file = Path(ref_env)
        if not ref_file.is_file():
            self.skipTest('Sessão de referência local não presente.')
        sess = json.loads(ref_file.read_text(encoding='utf-8'))
        res_off = app_web.reclassify_session_items(sess, {'exif_photo_preserve': False}, overrides={})
        res_on = app_web.reclassify_session_items(sess, {'exif_photo_preserve': True}, overrides={})

        ids_off = {it['id'] for it in res_off['items'] if it['category'] == 'Prints_Mensagens'}
        ids_on = {it['id'] for it in res_on['items'] if it['category'] == 'Prints_Mensagens'}
        self.assertEqual(len(ids_off), 720)
        self.assertEqual(ids_off, ids_on)
        self.assertEqual(res_off['counts']['Revisar'], 341)
        self.assertEqual(res_on['counts']['Revisar'], 245)
        self.assertEqual(res_on['rule_v6_promoted'], 96)


if __name__ == '__main__':
    unittest.main()
