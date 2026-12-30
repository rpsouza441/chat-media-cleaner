from pathlib import Path

import numpy as np
import onnxruntime as ort
from huggingface_hub import hf_hub_download
from PIL import Image
from tokenizers import Tokenizer

CLIP_REPO = 'Xenova/clip-vit-base-patch32'
CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
CLIP_TEMPERATURE = 30.0
NEUTRAL_PAD_COLOR = (128, 128, 128)

# Passo 1 (balanceado 6 vs 6): Foto Real limpa vs. Não-Foto / Mensagem / Cartão.
STAGE1_PROMPTS = [
    ('Fotos_Outros', 'foto_animal', 'a clean real candid photograph of a pet, dog, cat, bird, or animal without text overlay'),
    ('Fotos_Outros', 'foto_planta', 'a clean real photograph of plants, flowers, garden, trees, or nature without any text'),
    ('Fotos_Outros', 'foto_paisagem', 'a clean real camera photograph of a beach, sunset, mountains, or landscape with no text'),
    ('Fotos_Outros', 'foto_comida', 'a clean real photograph of homemade food, bread, cake, meal, or drink without text'),
    ('Fotos_Outros', 'foto_pessoa_costas', 'a clean real candid photograph of a person from behind or side profile without text'),
    ('Fotos_Outros', 'foto_cena_real', 'a clean real camera photograph of a house, room, street, car, or everyday scene with no text'),
    ('Nao_Foto', 'print_tela', 'a smartphone screenshot of a chat app, WhatsApp conversation, or mobile screen interface'),
    ('Nao_Foto', 'cartao_mensagem', 'a good morning or good night greeting card with decorative text written over flowers or background'),
    ('Nao_Foto', 'cartao_paisagem', 'a landscape, beach, sunset, or nature photo with a quote, Bible verse, or greeting text written on it'),
    ('Nao_Foto', 'arte_ou_meme', 'a graphic poster, flyer, meme, or cartoon illustration with large text written on it'),
    ('Nao_Foto', 'comprovante_doc', 'a bank receipt, payment confirmation, medical prescription, invoice, or printed text document'),
    ('Nao_Foto', 'tela_texto', 'a screenshot or photograph of a phone screen displaying an email, chat bubbles, or message text'),
]

# Passo 2 (balanceado 3 vs 3, somente quando Não-Foto): Documentos vs. Prints/Mensagens.
STAGE2_NONPHOTO_PROMPTS = [
    ('Documentos', 'documento_papel', 'a photo of a paper document, medical prescription, handwritten note, business card, or printed letter'),
    ('Documentos', 'comprovante_fiscal', 'a bank receipt, payment confirmation, invoice, bill, or official document'),
    ('Documentos', 'foto_tela_email', 'a photograph of a phone or computer screen showing an email, official letter, or document'),
    ('Prints_Mensagens', 'print_tela', 'a smartphone screenshot of a chat app, WhatsApp conversation, or social media feed'),
    ('Prints_Mensagens', 'cartao_mensagem', 'a good morning or good night greeting card or quote text written over flowers or landscape'),
    ('Prints_Mensagens', 'arte_ou_meme', 'a graphic poster, flyer, meme, or cartoon illustration with text'),
]


def _to_clip_tensor(img_224: Image.Image) -> np.ndarray:
    arr = np.asarray(img_224, dtype=np.float32) / 255.0
    arr = (arr - CLIP_MEAN) / CLIP_STD
    return arr.transpose(2, 0, 1)[None]


def _preprocess_center(photo: Image.Image) -> np.ndarray:
    """Vista 1: recorte central 224x224 (referência padrão CLIP)."""
    w, h = photo.size
    if w < h:
        new_w, new_h = 224, max(224, round(h * 224 / w))
    else:
        new_h, new_w = 224, max(224, round(w * 224 / h))
    resized = photo.resize((new_w, new_h), Image.Resampling.BICUBIC)
    left = (new_w - 224) // 2
    top = (new_h - 224) // 2
    return _to_clip_tensor(resized.crop((left, top, left + 224, top + 224)))


def _preprocess_letterbox(photo: Image.Image) -> np.ndarray:
    """Vista 2: imagem inteira com proporção preservada e preenchimento neutro (captura texto nas bordas)."""
    w, h = photo.size
    scale = 224.0 / float(max(w, h))
    new_w = max(1, min(224, round(w * scale)))
    new_h = max(1, min(224, round(h * scale)))
    resized = photo.resize((new_w, new_h), Image.Resampling.BICUBIC)
    canvas = Image.new('RGB', (224, 224), NEUTRAL_PAD_COLOR)
    canvas.paste(resized, ((224 - new_w) // 2, (224 - new_h) // 2))
    return _to_clip_tensor(canvas)


def _l2_normalize(x: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(x, axis=-1, keepdims=True)
    return x / np.clip(norms, 1e-12, None)


def _encode_prompts(text_session, tokenizer, prompts):
    encoded = [tokenizer.encode(prompt).ids for _, _, prompt in prompts]
    max_len = max(len(ids) for ids in encoded)
    pad_id = tokenizer.token_to_id('<|endoftext|>') or 49407
    input_ids = np.full((len(encoded), max_len), pad_id, dtype=np.int64)
    for i, ids in enumerate(encoded):
        input_ids[i, : len(ids)] = ids
    embeds = text_session.run(None, {'input_ids': input_ids})[0]
    return _l2_normalize(embeds.astype(np.float32))


def _softmax_probs(image_embed: np.ndarray, text_embeds: np.ndarray) -> np.ndarray:
    sims = image_embed @ text_embeds.T
    logits = sims * CLIP_TEMPERATURE
    logits = logits - logits.max()
    probs = np.exp(logits)
    return probs / probs.sum()


class ClipClassifier:
    """Classificador semântico hierárquico com dupla vista (centro + inteira) via CLIP ViT-B/32 ONNX."""

    def __init__(self, model_dir: Path | None = None, confidence_threshold=0.60, doc_threshold=0.55):
        self.model_dir = Path(model_dir) if model_dir else Path(__file__).with_name('models') / 'clip-vit-b32'
        self.confidence_threshold = confidence_threshold
        self.doc_threshold = doc_threshold

        self.model_dir.mkdir(parents=True, exist_ok=True)
        print('Carregando classificador semântico CLIP ViT-B/32 (ONNX)...')
        vision_path = hf_hub_download(CLIP_REPO, 'onnx/vision_model_quantized.onnx', local_dir=str(self.model_dir))
        text_path = hf_hub_download(CLIP_REPO, 'onnx/text_model_quantized.onnx', local_dir=str(self.model_dir))
        tok_path = hf_hub_download(CLIP_REPO, 'tokenizer.json', local_dir=str(self.model_dir))

        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        self.vision_session = ort.InferenceSession(vision_path, opts, providers=['CPUExecutionProvider'])
        text_session = ort.InferenceSession(text_path, opts, providers=['CPUExecutionProvider'])
        raw_tok = Tokenizer.from_file(tok_path)
        tokenizer = raw_tok.compile() if hasattr(raw_tok, 'compile') else raw_tok

        self.s1_prompts = list(STAGE1_PROMPTS)
        self.s1_embeds = _encode_prompts(text_session, tokenizer, self.s1_prompts)
        self.s1_photo_mask = np.array([g == 'Fotos_Outros' for g, _, _ in self.s1_prompts], dtype=bool)
        self.s1_nonphoto_mask = ~self.s1_photo_mask

        self.s2_prompts = list(STAGE2_NONPHOTO_PROMPTS)
        self.s2_embeds = _encode_prompts(text_session, tokenizer, self.s2_prompts)
        self.s2_doc_mask = np.array([g == 'Documentos' for g, _, _ in self.s2_prompts], dtype=bool)
        self.s2_print_mask = ~self.s2_doc_mask
        print('CLIP dupla vista ativo (CPUExecutionProvider).')

    def _score_embed(self, image_embed: np.ndarray, is_screenshot_hint: bool):
        probs1 = _softmax_probs(image_embed, self.s1_embeds)
        p_photo = float(probs1[self.s1_photo_mask].sum())
        p_nonphoto = float(probs1[self.s1_nonphoto_mask].sum())
        if is_screenshot_hint:
            p_nonphoto = min(1.0, p_nonphoto + 0.12)
            p_photo = max(0.0, 1.0 - p_nonphoto)

        photo_indices = np.where(self.s1_photo_mask)[0]
        top_photo_label = self.s1_prompts[int(photo_indices[np.argmax(probs1[photo_indices])])][1]
        top_s1_label = self.s1_prompts[int(np.argmax(probs1))][1]

        probs2 = _softmax_probs(image_embed, self.s2_embeds)
        p_doc = float(probs2[self.s2_doc_mask].sum())
        p_print = float(probs2[self.s2_print_mask].sum())
        doc_indices = np.where(self.s2_doc_mask)[0]
        print_indices = np.where(self.s2_print_mask)[0]
        top_doc_label = self.s2_prompts[int(doc_indices[np.argmax(probs2[doc_indices])])][1]
        top_print_label = self.s2_prompts[int(print_indices[np.argmax(probs2[print_indices])])][1]

        return {
            'p_photo': round(p_photo, 5),
            'p_nonphoto': round(p_nonphoto, 5),
            'p_doc': round(p_doc, 5),
            'p_print': round(p_print, 5),
            'top_photo_label': top_photo_label,
            'top_s1_label': top_s1_label,
            'top_doc_label': top_doc_label,
            'top_print_label': top_print_label,
        }

    def analyze_image(self, photo: Image.Image, is_screenshot_hint: bool = False):
        """Avalia vista central + vista inteira (letterbox) em um único batch de 2 imagens."""
        batch = np.concatenate([_preprocess_center(photo), _preprocess_letterbox(photo)], axis=0)
        embeds = self.vision_session.run(None, {'pixel_values': batch})[0]
        embeds = _l2_normalize(embeds.astype(np.float32))

        center = self._score_embed(embeds[0], is_screenshot_hint=is_screenshot_hint)
        full = self._score_embed(embeds[1], is_screenshot_hint=is_screenshot_hint)

        # Combinação conservadora: média das duas vistas; divergência sinaliza texto nas bordas.
        p_photo = round((center['p_photo'] + full['p_photo']) / 2.0, 5)
        p_nonphoto = round((center['p_nonphoto'] + full['p_nonphoto']) / 2.0, 5)
        p_doc = round((center['p_doc'] + full['p_doc']) / 2.0, 5)
        p_print = round((center['p_print'] + full['p_print']) / 2.0, 5)
        divergence = round(abs(center['p_photo'] - full['p_photo']), 5)

        return {
            'p_photo': p_photo,
            'p_nonphoto': p_nonphoto,
            'p_doc': p_doc,
            'p_print': p_print,
            'top_photo_label': center['top_photo_label'],
            'top_s1_label': full['top_s1_label'] if full['p_nonphoto'] > center['p_nonphoto'] else center['top_s1_label'],
            'top_doc_label': full['top_doc_label'] if full['p_doc'] >= center['p_doc'] else center['top_doc_label'],
            'top_print_label': full['top_print_label'] if full['p_print'] >= center['p_print'] else center['top_print_label'],
            'center_p_photo': center['p_photo'],
            'full_p_photo': full['p_photo'],
            'full_p_nonphoto': full['p_nonphoto'],
            'full_p_print': full['p_print'],
            'view_divergence': divergence,
        }

    def classify_image(self, photo: Image.Image, is_screenshot_hint: bool = False):
        raw = self.analyze_image(photo, is_screenshot_hint=is_screenshot_hint)
        return classify_clip_scores(
            raw,
            confidence_threshold=self.confidence_threshold,
            doc_threshold=self.doc_threshold,
        )


def classify_clip_scores(raw: dict, confidence_threshold: float = 0.60, doc_threshold: float = 0.55):
    """Função pura (em memória) seguindo a Seção 1.3: exige evidência positiva para mensagem."""
    p_photo = raw['p_photo']
    p_nonphoto = raw['p_nonphoto']
    p_doc = raw['p_doc']
    p_print = raw['p_print']

    if p_photo >= confidence_threshold:
        return 'Fotos_Outros', f"clip:{raw['top_photo_label']}", p_photo

    if p_nonphoto >= confidence_threshold:
        if p_doc >= doc_threshold:
            return 'Documentos', f"clip:{raw['top_doc_label']}", p_doc
        if p_print >= confidence_threshold and p_print > p_doc:
            return 'Prints_Mensagens', f"clip:{raw['top_print_label']}", p_print
        return 'Revisar', 'duvida_doc_ou_mensagem', max(p_doc, p_print)

    return 'Revisar', f"clip_incerto:{raw['top_s1_label']}", max(p_photo, p_nonphoto)
