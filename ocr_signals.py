import re
import unicodedata
import numpy as np
from PIL import Image

# Padrões normalizados (sem acento, minúsculos) para reconhecimento de cartões/mensagens.
GREETING_PATTERNS = (
    'bom dia',
    'boa tarde',
    'boa noite',
    'lindo dia',
    'otimo dia',
    'otima semana',
    'feliz semana',
    'feliz sabado',
    'feliz domingo',
    'feliz segunda',
    'feliz terca',
    'feliz quarta',
    'feliz quinta',
    'feliz sexta',
    'feliz natal',
    'feliz ano novo',
    'bom descanso',
    'que deus',
    'deus te abencoe',
    'deus abencoe',
    'deus e fiel',
    'sob a protecao de deus',
    'paz do senhor',
    'temor do senhor',
    'a ti senhor',
    'gloria do teu nome',
    'proverbios',
    'salmos',
    'versiculo',
    'amem',
    'oracao',
    'abencoado',
    'abencoada',
    'gratidao',
    'compartilhe',
    'envie para',
    'eu desejo',
    'mensagem de',
)

DOCUMENT_PATTERNS = (
    'receituario',
    'uso oral',
    'posologia',
    'crm',
    'comprovante',
    'transferencia',
    'chave pix',
    'pix enviado',
    'pix recebido',
    'nota fiscal',
    'danfe',
    'boleto',
    'vencimento',
    'codigo de barras',
    'extrato',
    'fatura',
    'cpf',
    'cnpj',
    'oficio',
    'ministerio',
    'protocolo',
    'processo',
    'assinatura',
    'declaracao',
    'atestado',
    'exame',
    'laudo',
)

CHAT_UI_PATTERNS = (
    'encaminhada',
    'digitando',
    'visto por ultimo',
    'responder',
    'mensagem apagada',
    'adicionar aos contatos',
    'enviar mensagem',
)

# Datas isoladas de câmera (ex.: 24/12/2026 ou 2026-12-24 14:30) ou handles isolados (@nome)
_DATE_RE = re.compile(r'^\s*\d{1,4}[/\-\.]\d{1,2}[/\-\.]\d{2,4}(\s+\d{1,2}:\d{2}(:\d{2})?)?\s*$')
_WATERMARK_RE = re.compile(r'^\s*(@[\w\.]+|by\s+\w+[\w\s]{0,18})\s*$')


def normalize_text(text: str) -> str:
    nfkd = unicodedata.normalize('NFKD', text)
    no_accents = ''.join(ch for ch in nfkd if not unicodedata.combining(ch))
    lowered = no_accents.lower()
    cleaned = re.sub(r'[^a-z0-9\s@/\-:\.]', ' ', lowered)
    return re.sub(r'\s+', ' ', cleaned).strip()


def _box_metrics(box, img_w: int, img_h: int):
    xs = [pt[0] for pt in box]
    ys = [pt[1] for pt in box]
    x1, x2 = max(0.0, min(xs)), min(float(img_w), max(xs))
    y1, y2 = max(0.0, min(ys)), min(float(img_h), max(ys))
    area = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    y_center = (y1 + y2) / 2.0 / max(1.0, float(img_h))
    is_edge = y_center <= 0.24 or y_center >= 0.76
    return area / max(1.0, float(img_w * img_h)), is_edge


def extract_signals_from_ocr_result(ocr_result, img_w: int, img_h: int) -> dict:
    """Converte saída bruta do OCR em sinais derivados (sem reter texto nem coordenadas)."""
    if not ocr_result:
        return {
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
        }

    meaningful_boxes = 0
    total_words = 0
    total_area = 0.0
    edge_boxes = 0
    normalized_chunks = []

    for item in ocr_result:
        if len(item) < 3:
            continue
        box, raw_txt, conf = item[0], item[1], float(item[2])
        if conf < 0.55 or not raw_txt:
            continue
        norm = normalize_text(str(raw_txt))
        if not norm:
            continue
        # Ignora datas isoladas de câmera ou marcas d'água minúsculas.
        if _DATE_RE.match(norm) or _WATERMARK_RE.match(norm):
            continue
        area_ratio, is_edge = _box_metrics(box, img_w, img_h)
        if area_ratio < 0.0008 and len(norm) <= 3:
            continue
        meaningful_boxes += 1
        words = [w for w in norm.split() if len(w) >= 2]
        total_words += len(words)
        total_area += area_ratio
        if is_edge:
            edge_boxes += 1
        normalized_chunks.append(norm)

    joined = ' '.join(normalized_chunks)
    greeting_hits = sum(1 for pat in GREETING_PATTERNS if pat in joined)
    document_hits = sum(1 for pat in DOCUMENT_PATTERNS if pat in joined)
    chat_ui_hits = sum(1 for pat in CHAT_UI_PATTERNS if pat in joined)

    # Composição de texto sobreposto: várias linhas/palavras ou área relevante,
    # nunca apenas 1 palavra isolada (placa de rua, rótulo curto, etc.).
    overlay_composition = (
        (meaningful_boxes >= 2 and total_words >= 4 and total_area >= 0.015)
        or (total_words >= 6 and total_area >= 0.025)
        or (greeting_hits >= 1 and total_area >= 0.012)
        or (greeting_hits >= 1 and edge_boxes >= 1 and total_words >= 2)
    )

    return {
        'available': True,
        'ran': True,
        'error': None,
        'box_count': meaningful_boxes,
        'word_count': total_words,
        'text_area_ratio': round(min(1.0, total_area), 5),
        'edge_text': edge_boxes > 0,
        'greeting_hits': greeting_hits,
        'document_hits': document_hits,
        'chat_ui_hits': chat_ui_hits,
        'overlay_composition': bool(overlay_composition),
    }


def unavailable_ocr_signals(error: str | None = None, ran: bool = False) -> dict:
    return {
        'available': False,
        'ran': ran,
        'error': error,
        'box_count': 0,
        'word_count': 0,
        'text_area_ratio': 0.0,
        'edge_text': False,
        'greeting_hits': 0,
        'document_hits': 0,
        'chat_ui_hits': 0,
        'overlay_composition': False,
    }


class LocalOcrAnalyzer:
    """Wrapper seguro para RapidOCR (ONNX local) que retorna apenas sinais derivados."""

    def __init__(self, max_side: int = 960):
        self.max_side = max_side
        self.engine = None
        self.available = False
        self.init_error = None
        try:
            from rapidocr_onnxruntime import RapidOCR

            self.engine = RapidOCR()
            self.available = True
            print('OCR local ativo (RapidOCR ONNX).')
        except Exception as exc:
            self.init_error = str(exc)
            print(f'[Aviso] OCR local indisponível: {exc}')

    def analyze(self, photo: Image.Image) -> dict:
        if not self.available or self.engine is None:
            return unavailable_ocr_signals(self.init_error, ran=False)
        try:
            w, h = photo.size
            if max(w, h) > self.max_side:
                scale = self.max_side / float(max(w, h))
                resized = photo.resize(
                    (max(1, round(w * scale)), max(1, round(h * scale))),
                    Image.Resampling.BILINEAR,
                )
            else:
                resized = photo
            arr = np.asarray(resized.convert('RGB'))
            result, _ = self.engine(arr)
            return extract_signals_from_ocr_result(result, resized.width, resized.height)
        except Exception as exc:
            return unavailable_ocr_signals(str(exc), ran=True)
