import base64
import json
import math
import os
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from io import BytesIO
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urlparse

import requests
from requests.adapters import HTTPAdapter
from bs4 import BeautifulSoup
from PIL import Image

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Cache-Control": "no-cache",
}

TIMEOUT = 10

import threading as _threading

_THREAD_LOCAL = _threading.local()


class _ThreadSafeSessionProxy:
    def _get(self) -> requests.Session:
        sess = getattr(_THREAD_LOCAL, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update(HEADERS)
            adapter = HTTPAdapter(pool_connections=10, pool_maxsize=10)
            sess.mount("http://", adapter)
            sess.mount("https://", adapter)
            _THREAD_LOCAL.session = sess
        return sess

    def get(self, *args, **kwargs):
        return self._get().get(*args, **kwargs)

    def post(self, *args, **kwargs):
        return self._get().post(*args, **kwargs)


_HTTP_SESSION = _ThreadSafeSessionProxy()


LOJAS_FISICAS_IRATI_PR = {
    "magalu": "Magalu (Centro - Irati/PR)",
    "magazine luiza": "Magazine Luiza (Centro - Irati/PR)",
    "lojas mm": "Lojas MM (Centro - Irati/PR)",
    "nissei": "Farmácias Nissei (Centro - Irati/PR)",
    "poupa preco": "Farmácia Poupa Preço (Vila São João - Irati/PR)",
    "muffato": "Grupo Muffato / Max (Irati/PR)",
    "superpao": "Superpão (Irati/PR)",
    "ivasko": "Grupo Ivasko (Irati/PR)",
    "boticario": "O Boticário (Irati/PR)",
}


def limpar_preco(valor_str: str) -> Optional[float]:
    if not valor_str:
        return None
    texto = str(valor_str).strip()
    match_br = re.search(r"(\d{1,3}(?:\.\d{3})+,\d{2}|\d+,\d{2})", texto)
    if match_br:
        num = match_br.group(1).replace(".", "").replace(",", ".")
        try:
            return round(float(num), 2)
        except ValueError:
            return None

    match_en = re.search(r"(\d+(?:\.\d{1,2})?)", texto.replace(",", ""))
    if match_en:
        try:
            return round(float(match_en.group(1)), 2)
        except ValueError:
            return None
    return None


def classificar_tipo_loja_irati(loja: str, url: str = "", texto_extra: str = "", forcar_irati: bool = False) -> Tuple[str, str]:
    loja_low = (loja or "").lower()
    url_low = (url or "").lower()
    extra_low = (texto_extra or "").lower()

    for chave, rotulo in LOJAS_FISICAS_IRATI_PR.items():
        if chave in loja_low or chave.replace(" ", "") in url_low:
            return "fisica", rotulo

    if forcar_irati or ("irati" in extra_low and ("pr" in extra_low or "parana" in extra_low or "paraná" in extra_low)):
        return "fisica", f"{loja} (Irati/PR)"

    return "online", loja


def eh_busca_generica(termo: str) -> bool:
    tokens = _normalizar_tokens(termo)
    modelos_reais = {t for t in tokens if any(c.isalpha() for c in t) and any(c.isdigit() for c in t)}
    return len(modelos_reais) == 0 and len(tokens) <= 5


def _detectar_mime_imagem(img_bytes: bytes) -> str:
    if img_bytes.startswith(b"\x89PNG"):
        return "image/png"
    if img_bytes.startswith(b"RIFF") and b"WEBP" in img_bytes[:16]:
        return "image/webp"
    return "image/jpeg"


GEMINI_MODELOS_ATIVOS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
]


def _chamar_gemini_sdk_texto_ou_imagem(prompt: str, gemini_api_key: str, img_bytes: Optional[bytes] = None) -> str:
    """Usa o SDK oficial google-genai quando disponível (suporta chaves AQ. e PIL.Image nativamente)."""
    try:
        from google import genai
        client = genai.Client(api_key=gemini_api_key.strip())
        contents = [prompt]
        if img_bytes:
            img = Image.open(BytesIO(img_bytes)).convert("RGB")
            img.thumbnail((600, 600), Image.Resampling.BILINEAR)
            contents = [img, prompt]
        for modelo in GEMINI_MODELOS_ATIVOS:
            try:
                resp = client.models.generate_content(model=modelo, contents=contents)
                if getattr(resp, "text", None):
                    return resp.text.strip()
            except Exception as e:
                if "404" in str(e) or "NOT_FOUND" in str(e):
                    continue
                raise
    except ImportError:
        pass
    return ""


def _chamar_gemini_rest(payload: dict, gemini_api_key: str, timeout: int = 35) -> str:
    """Chama a API do Gemini enviando a chave no cabeçalho x-goog-api-key (obrigatório para chaves AQ.)."""
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": gemini_api_key.strip(),
    }
    ultimo_erro = None
    for modelo in GEMINI_MODELOS_ATIVOS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
        try:
            resp = _HTTP_SESSION.post(url, json=payload, headers=headers, timeout=timeout)
            if resp.status_code == 404:
                ultimo_erro = f"Modelo {modelo} indisponível (404)"
                continue
            resp.raise_for_status()
            data = resp.json()
            texto = (
                data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
                .strip()
            )
            if texto:
                return texto
        except requests.RequestException as exc:
            ultimo_erro = str(exc)
            continue
    # Autodescoberta de modelos ativos caso os nomes fixos retornem 404
    try:
        r_list = _HTTP_SESSION.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers=headers,
            timeout=10,
        )
        if r_list.status_code == 200:
            modelos = r_list.json().get("models", [])
            candidatos = [
                m["name"].replace("models/", "")
                for m in modelos
                if "generateContent" in (m.get("supportedGenerationMethods") or [])
            ]
            # Prioriza modelos Flash
            candidatos.sort(key=lambda n: ("flash" not in n.lower(), n))
            for mod in candidatos[:4]:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{mod}:generateContent"
                resp = _HTTP_SESSION.post(url, json=payload, headers=headers, timeout=timeout)
                if resp.status_code == 200:
                    data = resp.json()
                    texto = (
                        data.get("candidates", [{}])[0]
                        .get("content", {})
                        .get("parts", [{}])[0]
                        .get("text", "")
                        .strip()
                    )
                    if texto:
                        return texto
    except Exception:
        pass

    raise RuntimeError(ultimo_erro or "Nenhum modelo Gemini disponível.")


def identificar_produto_por_foto(img_bytes: bytes, gemini_api_key: str) -> Dict:
    """
    Usa Gemini Vision para identificar marca, modelo e nome exato
    do produto fotografado pela câmera ou galeria.
    """
    if not img_bytes or not gemini_api_key:
        return {"sucesso": False, "nome": "", "erro": "Chave GEMINI_API_KEY não configurada."}

    try:
        im = Image.open(BytesIO(img_bytes)).convert("RGB")
        im.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        buf = BytesIO()
        im.save(buf, format="JPEG", quality=85, optimize=True)
        img_bytes = buf.getvalue()
        mime_type = "image/jpeg"
    except Exception:
        mime_type = _detectar_mime_imagem(img_bytes)
    b64 = base64.b64encode(img_bytes).decode("utf-8")
    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            "Identifique o produto principal desta foto (marca, modelo, linha e tamanho/capacidade se visível) "
                            "para pesquisar o preço em lojas brasileiras. Responda APENAS com o nome curto e direto do produto, "
                            "sem explicações, sem aspas e sem pontuação final."
                        )
                    },
                    {"inline_data": {"mime_type": mime_type, "data": b64}},
                ]
            }
        ]
    }
    try:
        prompt_foto = (
            "Identifique o produto principal desta foto (marca, modelo, linha e tamanho/capacidade se visível) "
            "para pesquisar o preço em lojas brasileiras. Responda APENAS com o nome curto e direto do produto, "
            "sem explicações, sem aspas e sem pontuação final."
        )
        texto = _chamar_gemini_sdk_texto_ou_imagem(prompt_foto, gemini_api_key, img_bytes=img_bytes)
        if not texto:
            texto = _chamar_gemini_rest(payload, gemini_api_key, timeout=35)
        return {"sucesso": True, "nome": texto[:100], "erro": None}
    except Exception as exc:
        return {"sucesso": False, "nome": "", "erro": f"Erro ao analisar imagem: {exc}"}


def gerar_dica_compra_ia(termo: str, gemini_api_key: str) -> str:
    if not termo or not gemini_api_key:
        return ""
    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            f"Para quem vai comprar '{termo}' no Brasil, cite em no máximo 2 frases curtas "
                            "quais marcas ou especificações costumam ter melhor custo-benefício e avaliação dos compradores. "
                            "Seja direto e sem introduções."
                        )
                    }
                ]
            }
        ]
    }
    try:
        return _chamar_gemini_rest(payload, gemini_api_key, timeout=10)
    except Exception:
        return ""


def sugerir_produtos_ia(termo: str, gemini_api_key: str) -> List[str]:
    """
    Para buscas genéricas (ex: 'kit 2 travesseiros'), pede ao Gemini recomendações
    dos melhores e mais bem avaliados produtos específicos vendidos no Brasil.
    """
    if not termo or not gemini_api_key:
        return []
    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            f"Me indique 4 opções específicas (com marca e linha/modelo real vendidos no Brasil) "
                            f"consideradas as melhores e mais bem avaliadas para '{termo}'. "
                            "Responda APENAS com os 4 nomes de produtos, um por linha, sem numeração, sem marcadores e sem explicações."
                        )
                    }
                ]
            }
        ]
    }
    try:
        resp_txt = _chamar_gemini_rest(payload, gemini_api_key, timeout=15)
        linhas = [
            re.sub(r"^[\d\-\*•.\)\s]+", "", l).strip()
            for l in resp_txt.splitlines()
        ]
        return [l for l in linhas if len(l) >= 5][:4]
    except Exception:
        return []


def _baixar_imagem(url: str) -> Optional[Image.Image]:
    if not url or not str(url).startswith(("http://", "https://")):
        return None
    try:
        resp = _HTTP_SESSION.get(url, headers=HEADERS, timeout=3.5)
        resp.raise_for_status()
        img = Image.open(BytesIO(resp.content)).convert("RGB")
        return img
    except Exception:
        return None


def _calcular_assinatura_visual(img: Image.Image) -> Tuple[int, List[float]]:
    cinza = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = list(cinza.getdata())
    dhash = 0
    for y in range(8):
        offset = y * 9
        for x in range(8):
            if pixels[offset + x] > pixels[offset + x + 1]:
                dhash |= 1 << (y * 8 + x)

    peq = img.resize((48, 48), Image.Resampling.BILINEAR)
    hist_bruto = peq.histogram()
    hist = []
    for canal in range(3):
        base = canal * 256
        for b in range(16):
            hist.append(float(sum(hist_bruto[base + b * 16 : base + (b + 1) * 16])))
    norma = math.sqrt(sum(v * v for v in hist)) or 1.0
    hist_norm = [v / norma for v in hist]
    return dhash, hist_norm


def comparar_imagens(img_a: Image.Image, img_b: Image.Image) -> float:
    hash_a, hist_a = _calcular_assinatura_visual(img_a)
    hash_b, hist_b = _calcular_assinatura_visual(img_b)

    dist_hamming = (hash_a ^ hash_b).bit_count()
    sim_estrutura = 1.0 - (dist_hamming / 64.0)
    sim_cor = sum(a * b for a, b in zip(hist_a, hist_b))

    return round(max(0.0, min(1.0, 0.65 * sim_estrutura + 0.35 * sim_cor)), 4)


def filtrar_por_similaridade_visual(
    ofertas: List[Dict],
    imagem_referencia_url: str = "",
    imagem_referencia_bytes: Optional[bytes] = None,
    limiar: float = 0.56,
) -> List[Dict]:
    if not ofertas:
        return ofertas

    img_ref = None
    if imagem_referencia_bytes:
        try:
            img_ref = Image.open(BytesIO(imagem_referencia_bytes)).convert("RGB")
        except Exception:
            img_ref = None

    if img_ref is None:
        ref_url = imagem_referencia_url or next((o.get("imagem_url", "") for o in ofertas if o.get("imagem_url")), "")
        if not ref_url:
            return ofertas
        img_ref = _baixar_imagem(ref_url)

    if img_ref is None:
        return ofertas

    urls_unicas = list({o.get("imagem_url", "") for o in ofertas if o.get("imagem_url")})[:12]
    scores_por_url: Dict[str, float] = {}

    with ThreadPoolExecutor(max_workers=8) as executor:
        futuros = {executor.submit(_baixar_imagem, u): u for u in urls_unicas}
        for fut in as_completed(futuros):
            u = futuros[fut]
            try:
                img_cand = fut.result()
                if img_cand is not None:
                    scores_por_url[u] = comparar_imagens(img_ref, img_cand)
            except Exception:
                continue

    filtradas: List[Dict] = []
    for of in ofertas:
        u = of.get("imagem_url", "")
        if u in scores_por_url:
            if scores_por_url[u] >= limiar:
                filtradas.append(of)
        else:
            filtradas.append(of)

    return filtradas if filtradas else ofertas


def _converter_data_serper(data_str: str) -> str:
    agora = datetime.now()
    if not data_str:
        return agora.strftime("%Y-%m-%d %H:%M:%S")

    txt = data_str.strip().lower()
    m_dias = re.search(r"h[aá]\s+(\d+)\s+dia", txt)
    if m_dias:
        return (agora - timedelta(days=int(m_dias.group(1)))).strftime("%Y-%m-%d 12:00:00")

    m_sem = re.search(r"h[aá]\s+(\d+)\s+semana", txt)
    if m_sem:
        return (agora - timedelta(days=int(m_sem.group(1)) * 7)).strftime("%Y-%m-%d 12:00:00")

    m_mes = re.search(r"h[aá]\s+(\d+)\s+m[eê]s", txt)
    if m_mes:
        return (agora - timedelta(days=int(m_mes.group(1)) * 30)).strftime("%Y-%m-%d 12:00:00")

    meses = {
        "jan": 1, "fev": 2, "mar": 3, "abr": 4, "mai": 5, "jun": 6,
        "jul": 7, "ago": 8, "set": 9, "out": 10, "nov": 11, "dez": 12,
        "feb": 2, "apr": 4, "may": 5, "aug": 8, "sep": 9, "oct": 10, "dec": 12,
    }
    m_pt = re.search(r"(\d{1,2})\s+de\s+([a-z]{3})[a-z.]*\s+de\s+(\d{4})", txt)
    if m_pt:
        dia = int(m_pt.group(1))
        mes = meses.get(m_pt.group(2), 1)
        ano = int(m_pt.group(3))
        try:
            return datetime(ano, mes, dia, 12, 0, 0).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass

    m_br = re.search(r"(\d{2})/(\d{2})/(\d{4})", txt)
    if m_br:
        try:
            return datetime(int(m_br.group(3)), int(m_br.group(2)), int(m_br.group(1)), 12, 0, 0).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass

    return agora.strftime("%Y-%m-%d %H:%M:%S")


def _extrair_imagem_pagina(soup: BeautifulSoup) -> str:
    og_img = soup.find("meta", attrs={"property": "og:image"})
    if og_img and og_img.get("content"):
        return og_img["content"].strip()
    tw_img = soup.find("meta", attrs={"name": "twitter:image"})
    if tw_img and tw_img.get("content"):
        return tw_img["content"].strip()
    return ""


def _extrair_preco_json_ld(soup: BeautifulSoup) -> Optional[float]:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue

        itens = data if isinstance(data, list) else [data]
        for item in itens:
            if not isinstance(item, dict):
                continue
            offers = item.get("offers")
            if isinstance(offers, dict):
                preco = offers.get("price") or offers.get("lowPrice")
                if preco is not None:
                    val = limpar_preco(str(preco))
                    if val and val > 0:
                        return val
            elif isinstance(offers, list) and offers:
                preco = offers[0].get("price") or offers[0].get("lowPrice")
                if preco is not None:
                    val = limpar_preco(str(preco))
                    if val and val > 0:
                        return val
    return None


def _extrair_preco_meta(soup: BeautifulSoup) -> Optional[float]:
    meta_props = [
        ("property", "product:price:amount"),
        ("property", "og:price:amount"),
        ("itemprop", "price"),
        ("name", "twitter:data1"),
    ]
    for attr, val in meta_props:
        tag = soup.find("meta", attrs={attr: val})
        if tag and tag.get("content"):
            preco = limpar_preco(tag["content"])
            if preco and preco > 0:
                return preco
    return None


def _extrair_preco_seletores(soup: BeautifulSoup) -> Optional[float]:
    seletores = [
        ".andes-money-amount__fraction",
        ".a-price .a-offscreen",
        "[data-testid='price-value']",
        "[data-testid='price-current']",
        "[itemprop='price']",
        ".price",
        ".preco",
        ".valor",
    ]
    for sel in seletores:
        el = soup.select_one(sel)
        if el:
            preco = limpar_preco(el.get_text(" ", strip=True))
            if preco and preco > 0:
                return preco
    return None


def _extrair_preco_scripts_json(html_text: str) -> Optional[float]:
    padroes = [
        r'"(?:bestPrice|spotPrice|salePrice|lowPrice|priceAmount|preco|price)"\s*:\s*"?(?:R\$\s*)?(\d+(?:[.,]\d{1,2})?)"?',
        r'"amount"\s*:\s*(\d+(?:\.\d{1,2})?)\s*,\s*"currency"\s*:\s*"BRL"',
    ]
    for padrao in padroes:
        matches = re.findall(padrao, html_text)
        for m in matches:
            val = limpar_preco(m)
            if val and 1.0 <= val <= 500000.0:
                return val
    return None


def _normalizar_tokens(nome: str) -> set:
    texto = unicodedata.normalize("NFKD", nome.lower()).encode("ascii", "ignore").decode("ascii")
    texto = re.sub(r"(\d+)\s+(g|kg|ml|l|w|gb|tb|pol|un|unidades|bocas|pares)\b", r"\1\2", texto)
    texto = re.sub(r"[^a-z0-9\s]", " ", texto)

    sinonimos = {
        "sensitive": "sensivel",
        "black": "preto",
        "white": "branco",
        "gen": "geracao",
        "canais": "",
        "canal": "",
        "bluetooth": "bt",
        "unidade": "un",
        "unidades": "un",
        "meias": "meia",
    }
    stop = {
        "de", "da", "do", "dos", "das", "com", "para", "e", "em",
        "na", "no", "a", "o", "por", "original", "novo", "nova",
    }

    tokens = set()
    for t in texto.split():
        t = sinonimos.get(t, t)
        if t and t not in stop and (len(t) > 1 or t.isdigit()):
            tokens.add(t)
    return tokens


def _extrair_codigos_modelo(tokens: set) -> set:
    return {t for t in tokens if any(c.isdigit() for c in t)}


def filtrar_por_relevancia(termo: str, ofertas: List[Dict], precisao_minima: float = 0.85) -> List[Dict]:
    tokens_busca = _normalizar_tokens(termo)
    if not tokens_busca:
        return ofertas

    modelos_busca = _extrair_codigos_modelo(tokens_busca)
    palavras_acessorio = {
        "capa", "pelicula", "peca", "pecas", "botao", "botoes", "maniplo",
        "suporte", "vidro", "queimador", "bico", "grade", "trempe", "cabo",
        "fonte", "carregador", "controle", "manual", "adesivo",
    }
    busca_eh_acessorio = bool(tokens_busca & palavras_acessorio)

    filtradas: List[Dict] = []
    for of in ofertas:
        tokens_titulo = _normalizar_tokens(of["titulo"])
        if not tokens_titulo:
            continue

        if not busca_eh_acessorio and (tokens_titulo & palavras_acessorio):
            continue

        if modelos_busca and not modelos_busca.issubset(tokens_titulo):
            continue

        cobertura = len(tokens_busca & tokens_titulo) / len(tokens_busca)
        if cobertura >= precisao_minima:
            filtradas.append(of)

    return filtradas


def agrupar_ofertas_por_produto(ofertas: List[Dict], ordenar_por_popularidade: bool = False) -> List[Dict]:
    grupos: List[Dict] = []

    for oferta in ofertas:
        tokens = _normalizar_tokens(oferta["titulo"])
        modelos = _extrair_codigos_modelo(tokens)
        grupo_alvo = None
        melhor_score = 0.0

        for g in grupos:
            g_tokens = g["_tokens"]
            if not tokens or not g_tokens:
                continue

            g_modelos = g["_modelos"]
            if modelos and g_modelos and modelos != g_modelos:
                if not (modelos.issubset(g_modelos) or g_modelos.issubset(modelos)):
                    continue

            inter = len(tokens & g_tokens)
            uniao = len(tokens | g_tokens)
            min_len = min(len(tokens), len(g_tokens))

            jaccard = inter / uniao if uniao > 0 else 0.0
            overlap = inter / min_len if min_len > 0 else 0.0

            score = max(jaccard, overlap * 0.85)
            if (jaccard >= 0.65 or overlap >= 0.82) and score > melhor_score:
                melhor_score = score
                grupo_alvo = g

        if grupo_alvo is None:
            grupos.append(
                {
                    "nome": oferta["titulo"],
                    "imagem_url": oferta.get("imagem_url", ""),
                    "ofertas": [oferta],
                    "_tokens": tokens,
                    "_modelos": modelos,
                    "_chaves_vistas": {(oferta["loja"].lower(), round(oferta["preco"], 2))},
                    "_urls_vistas": {oferta.get("url", "").strip()},
                }
            )
        else:
            if 10 <= len(oferta["titulo"]) < len(grupo_alvo["nome"]):
                grupo_alvo["nome"] = oferta["titulo"]
            chave = (oferta["loja"].lower(), round(oferta["preco"], 2))
            url_of = oferta.get("url", "").strip()
            if chave not in grupo_alvo["_chaves_vistas"] and (not url_of or url_of not in grupo_alvo["_urls_vistas"]):
                grupo_alvo["ofertas"].append(oferta)
                grupo_alvo["_chaves_vistas"].add(chave)
                if url_of:
                    grupo_alvo["_urls_vistas"].add(url_of)
            if not grupo_alvo["imagem_url"] and oferta.get("imagem_url"):
                grupo_alvo["imagem_url"] = oferta["imagem_url"]

    resultado_final: List[Dict] = []
    for g in grupos:
        ofertas_ord = sorted(g["ofertas"], key=lambda x: x["preco"])
        precos = [o["preco"] for o in ofertas_ord]
        fontes = sorted({o["fonte"] for o in ofertas_ord})
        ofertas_online = [o for o in ofertas_ord if o.get("tipo_loja", "online") == "online"]
        ofertas_fisicas = [o for o in ofertas_ord if o.get("tipo_loja") == "fisica"]

        notas = [float(o["nota"]) for o in ofertas_ord if o.get("nota")]
        avaliacoes = [int(o["avaliacoes"]) for o in ofertas_ord if o.get("avaliacoes")]
        nota_media = round(max(notas), 1) if notas else None
        total_aval = max(avaliacoes) if avaliacoes else 0
        recomendado = any(o.get("recomendado_comunidade") for o in ofertas_ord)

        score_pop = (nota_media or 0.0) * math.log10(total_aval + 10) + (2.0 if recomendado else 0.0) + len(ofertas_ord) * 0.5

        resultado_final.append(
            {
                "nome": g["nome"],
                "imagem_url": g["imagem_url"],
                "menor_preco": min(precos),
                "maior_preco": max(precos),
                "media_ofertas": round(sum(precos) / len(precos), 2),
                "nota": nota_media,
                "avaliacoes": total_aval,
                "recomendado": recomendado,
                "score_popularidade": round(score_pop, 3),
                "fontes": fontes,
                "ofertas": ofertas_ord,
                "ofertas_online": ofertas_online,
                "ofertas_fisicas": ofertas_fisicas,
            }
        )

    if ordenar_por_popularidade:
        resultado_final.sort(key=lambda x: (-x["score_popularidade"], x["menor_preco"]))
    else:
        resultado_final.sort(key=lambda x: x["menor_preco"])
    return resultado_final


def buscar_historico_web(nome_produto: str, serper_api_key: Optional[str] = None) -> List[Dict]:
    serper_key = serper_api_key or os.getenv("SERPER_API_KEY")
    if not serper_key or not nome_produto.strip():
        return []

    url = "https://google.serper.dev/search"
    query = (
        f'"{nome_produto.strip()}" '
        "(site:promobit.com.br OR site:pelando.com.br OR site:buscape.com.br OR "
        'site:zoom.com.br OR "menor preço" OR "histórico de preços")'
    )
    payload = {"q": query, "gl": "br", "hl": "pt-br", "num": 12}
    headers = {"X-API-KEY": serper_key.strip(), "Content-Type": "application/json"}

    try:
        resp = _HTTP_SESSION.post(url, json=payload, headers=headers, timeout=TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException:
        return []

    registros_hist: List[Dict] = []
    for item in data.get("organic", []):
        texto = f"{item.get('title', '')} {item.get('snippet', '')}"
        precos_txt = re.findall(r"R\$\s*(\d{1,3}(?:\.\d{3})*,\d{2})", texto)
        if not precos_txt and item.get("priceRange"):
            p_range = limpar_preco(str(item["priceRange"]))
            if p_range:
                precos_txt = [str(p_range)]

        data_iso = _converter_data_serper(item.get("date") or texto)
        fonte = urlparse(item.get("link", "")).netloc.replace("www.", "") or "Histórico Web"

        for p_str in precos_txt[:2]:
            val = limpar_preco(p_str)
            if val and val > 1.0:
                registros_hist.append(
                    {
                        "preco": val,
                        "data": data_iso,
                        "fonte": f"Histórico ({fonte})",
                        "url": item.get("link", ""),
                    }
                )
    return registros_hist


def buscar_preco_url(
    url: str,
    nome_produto: str = "",
    serper_api_key: Optional[str] = None,
    imagem_referencia_url: str = "",
) -> Dict:
    titulo = None
    loja = urlparse(url).netloc.replace("www.", "")
    imagem_url = ""
    preco = None
    erro_http = None

    eh_google = "google.com" in loja
    if not eh_google:
        try:
            resp = _HTTP_SESSION.get(url, headers=HEADERS, timeout=TIMEOUT)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            titulo = soup.title.get_text(strip=True) if soup.title else "Produto"
            imagem_url = _extrair_imagem_pagina(soup)

            preco = (
                _extrair_preco_json_ld(soup)
                or _extrair_preco_meta(soup)
                or _extrair_preco_seletores(soup)
                or _extrair_preco_scripts_json(resp.text)
            )

            if preco is None:
                texto_visivel = soup.get_text(" ", strip=True)
                match = re.search(r"R\$\s*(\d{1,3}(?:\.\d{3})*,\d{2})", texto_visivel)
                if match:
                    preco = limpar_preco(match.group(1))
        except requests.RequestException as exc:
            erro_http = str(exc)

    ofertas_encontradas: List[Dict] = []
    if preco is not None and not eh_google:
        tipo_l, nome_l = classificar_tipo_loja_irati(loja or "Loja Principal", url)
        ofertas_encontradas.append(
            {
                "titulo": nome_produto or titulo or "Oferta Principal",
                "preco": preco,
                "loja": nome_l,
                "url": url,
                "imagem_url": imagem_url,
                "tipo_loja": tipo_l,
                "fonte": "URL Direta",
            }
        )

    termo_busca = nome_produto.strip() or (titulo if titulo and titulo != "Produto" else "")
    serper_key = serper_api_key or os.getenv("SERPER_API_KEY")
    img_ref = imagem_referencia_url or imagem_url
    if termo_busca and serper_key:
        res_web = buscar_precos_web(
            termo_busca,
            max_resultados=40,
            serper_api_key=serper_key,
            imagem_referencia_url=img_ref,
        )
        if res_web["sucesso"] and res_web["resultados"]:
            vistas = {(o["loja"].lower(), round(o["preco"], 2)) for o in ofertas_encontradas}
            urls_vistas = {o.get("url", "").strip() for o in ofertas_encontradas if o.get("url")}
            for of in res_web["resultados"]:
                chave = (of["loja"].lower(), round(of["preco"], 2))
                u_of = of.get("url", "").strip()
                if chave not in vistas and (not u_of or u_of not in urls_vistas):
                    ofertas_encontradas.append(of)
                    vistas.add(chave)
                    if u_of:
                        urls_vistas.add(u_of)

            if preco is None:
                melhor = next(
                    (r for r in res_web["resultados"] if loja and not eh_google and loja.split(".")[0] in r["loja"].lower()),
                    res_web["resultados"][0],
                )
                preco = melhor["preco"]
                loja = melhor["loja"]
                if not imagem_url:
                    imagem_url = melhor.get("imagem_url", "")

    ofertas_encontradas.sort(key=lambda x: x["preco"])

    if preco is not None:
        return {
            "sucesso": True,
            "preco": preco,
            "titulo": titulo or nome_produto or "Produto",
            "loja": loja,
            "imagem_url": imagem_url,
            "ofertas_encontradas": ofertas_encontradas,
            "erro": None,
        }

    return {
        "sucesso": False,
        "preco": None,
        "titulo": titulo,
        "loja": loja,
        "imagem_url": imagem_url,
        "ofertas_encontradas": ofertas_encontradas,
        "erro": erro_http or "Não foi possível extrair o preço automaticamente.",
    }


def _buscar_via_serper_shopping(termo: str, api_key: str, max_resultados: int = 40, timeout: int = TIMEOUT) -> List[Dict]:
    url = "https://google.serper.dev/shopping"
    payload = {"q": termo, "gl": "br", "hl": "pt-br", "num": max_resultados}
    headers = {"X-API-KEY": api_key.strip(), "Content-Type": "application/json"}
    resp = _HTTP_SESSION.post(url, json=payload, headers=headers, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()

    resultados: List[Dict] = []
    for item in data.get("shopping", [])[:max_resultados]:
        preco_val = limpar_preco(str(item.get("price", "")))
        link = item.get("link") or ""
        img = item.get("imageUrl") or item.get("thumbnailUrl") or item.get("thumbnail") or ""
        loja_bruta = item.get("source") or urlparse(link).netloc.replace("www.", "")
        tipo_l, loja_nome = classificar_tipo_loja_irati(loja_bruta, link)
        nota = item.get("rating")
        avaliacoes = item.get("ratingCount") or item.get("reviews") or 0
        try:
            avaliacoes = int(str(avaliacoes).replace(".", "").replace(",", ""))
        except ValueError:
            avaliacoes = 0

        if preco_val and link:
            resultados.append(
                {
                    "titulo": str(item.get("title", termo))[:100],
                    "preco": preco_val,
                    "loja": loja_nome,
                    "url": link,
                    "imagem_url": img,
                    "tipo_loja": tipo_l,
                    "nota": nota,
                    "avaliacoes": avaliacoes,
                    "fonte": "Google Shopping",
                }
            )
    return resultados


def _buscar_via_serper_mais_vendidos_comunidade(termo: str, api_key: str) -> List[Dict]:
    url = "https://google.serper.dev/search"
    query = f'"{termo}" ("mais vendido" OR "melhor" OR "custo benefício" OR "avaliações") R$ -site:google.com'
    payload = {"q": query, "gl": "br", "hl": "pt-br", "num": 15}
    headers = {"X-API-KEY": api_key.strip(), "Content-Type": "application/json"}
    resp = _HTTP_SESSION.post(url, json=payload, headers=headers, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    resultados: List[Dict] = []
    for item in data.get("organic", []):
        link = item.get("link") or ""
        dominio = urlparse(link).netloc.lower().replace("www.", "")
        if not link or "google.com" in dominio:
            continue

        texto = f"{item.get('title', '')} {item.get('snippet', '')}"
        preco_val = None
        if item.get("priceRange"):
            preco_val = limpar_preco(str(item["priceRange"]))
        if not preco_val:
            match = re.search(r"R\$\s*(\d{1,3}(?:\.\d{3})*,\d{2})", texto)
            if match:
                preco_val = limpar_preco(match.group(1))

        if preco_val:
            tipo_l, loja_nome = classificar_tipo_loja_irati(dominio, link, texto)
            resultados.append(
                {
                    "titulo": str(item.get("title", termo)).split(" - ")[0].split(" | ")[0][:100],
                    "preco": preco_val,
                    "loja": loja_nome,
                    "url": link,
                    "imagem_url": item.get("thumbnailUrl") or "",
                    "tipo_loja": tipo_l,
                    "nota": item.get("rating"),
                    "avaliacoes": item.get("ratingCount") or 0,
                    "recomendado_comunidade": True,
                    "fonte": "Mais Vendidos / Comunidade",
                }
            )
    return resultados


def _buscar_via_serper_irati_pr(termo: str, api_key: str) -> List[Dict]:
    url = "https://google.serper.dev/search"
    query = f'"{termo}" "Irati" "PR" R$ -site:google.com'
    payload = {"q": query, "gl": "br", "hl": "pt-br", "num": 10}
    headers = {"X-API-KEY": api_key.strip(), "Content-Type": "application/json"}
    resp = _HTTP_SESSION.post(url, json=payload, headers=headers, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    resultados: List[Dict] = []
    for item in data.get("organic", []):
        link = item.get("link") or ""
        dominio = urlparse(link).netloc.lower().replace("www.", "")
        if not link or "google.com" in dominio:
            continue

        texto = f"{item.get('title', '')} {item.get('snippet', '')}"
        match = re.search(r"R\$\s*(\d{1,3}(?:\.\d{3})*,\d{2})", texto)
        preco_val = limpar_preco(match.group(1)) if match else None
        if preco_val:
            _, loja_nome = classificar_tipo_loja_irati(dominio, link, texto, forcar_irati=True)
            resultados.append(
                {
                    "titulo": str(item.get("title", termo)).split(" - ")[0].split(" | ")[0][:100],
                    "preco": preco_val,
                    "loja": loja_nome,
                    "url": link,
                    "imagem_url": item.get("thumbnailUrl") or "",
                    "tipo_loja": "fisica",
                    "fonte": "Loja Física Irati/PR",
                }
            )
    return resultados


def _buscar_via_serper_lojas_diretas(termo: str, api_key: str) -> List[Dict]:
    url = "https://google.serper.dev/search"
    query = f'"{termo}" R$ -site:google.com'
    payload = {"q": query, "gl": "br", "hl": "pt-br", "num": 20}
    headers = {"X-API-KEY": api_key.strip(), "Content-Type": "application/json"}
    resp = _HTTP_SESSION.post(url, json=payload, headers=headers, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    mapa_lojas = {
        "mercadolivre.com.br": "Mercado Livre",
        "amazon.com.br": "Amazon",
        "shopee.com.br": "Shopee",
        "magazineluiza.com.br": "Magalu",
        "kabum.com.br": "KaBuM!",
    }

    resultados: List[Dict] = []
    for item in data.get("organic", []):
        link = item.get("link") or ""
        dominio = urlparse(link).netloc.lower().replace("www.", "")
        if not link or "google.com" in dominio:
            continue

        loja_bruta = next((nome for dom, nome in mapa_lojas.items() if dom in dominio), dominio)
        texto = f"{item.get('title', '')} {item.get('snippet', '')}"
        preco_val = None
        if item.get("priceRange"):
            preco_val = limpar_preco(str(item["priceRange"]))
        if not preco_val:
            match = re.search(r"R\$\s*(\d{1,3}(?:\.\d{3})*,\d{2})", texto)
            if match:
                preco_val = limpar_preco(match.group(1))

        if preco_val:
            tipo_l, loja_nome = classificar_tipo_loja_irati(loja_bruta, link, texto)
            resultados.append(
                {
                    "titulo": str(item.get("title", termo)).split(" - ")[0].split(" | ")[0][:100],
                    "preco": preco_val,
                    "loja": loja_nome,
                    "url": link,
                    "imagem_url": item.get("thumbnailUrl") or "",
                    "tipo_loja": tipo_l,
                    "nota": item.get("rating"),
                    "avaliacoes": item.get("ratingCount") or 0,
                    "fonte": loja_bruta,
                }
            )
    return resultados


def _buscar_via_mercadolivre_html(termo: str, max_resultados: int) -> List[Dict]:
    slug = quote_plus(termo).replace("+", "-")
    url = f"https://lista.mercadolivre.com.br/{slug}"
    resp = _HTTP_SESSION.get(url, headers=HEADERS, timeout=TIMEOUT)
    if resp.status_code != 200:
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    resultados: List[Dict] = []
    cards = soup.select("li.ui-search-layout__item, div.poly-card")
    for card in cards:
        titulo_el = card.select_one("h2, a.poly-component__title, .ui-search-item__title")
        link_el = card.select_one("a[href]")
        preco_el = card.select_one(".andes-money-amount__fraction")
        img_el = card.select_one("img")
        if not (titulo_el and link_el and preco_el):
            continue
        centavos_el = card.select_one(".andes-money-amount__cents")
        preco_txt = preco_el.get_text(strip=True).replace(".", "")
        if centavos_el:
            preco_txt = f"{preco_txt},{centavos_el.get_text(strip=True)}"
        else:
            preco_txt = f"{preco_txt},00"
        preco_val = limpar_preco(preco_txt)
        img_url = ""
        if img_el:
            img_url = img_el.get("data-src") or img_el.get("src") or ""
        if preco_val:
            resultados.append(
                {
                    "titulo": titulo_el.get_text(strip=True)[:100],
                    "preco": preco_val,
                    "loja": "Mercado Livre",
                    "url": link_el["href"],
                    "imagem_url": img_url,
                    "tipo_loja": "online",
                    "fonte": "Mercado Livre",
                }
            )
        if len(resultados) >= max_resultados:
            break
    return resultados


def buscar_precos_web(
    termo: str,
    max_resultados: int = 40,
    serper_api_key: Optional[str] = None,
    serpapi_key: Optional[str] = None,
    imagem_referencia_url: str = "",
    imagem_referencia_bytes: Optional[bytes] = None,
    gemini_api_key: str = "",
) -> Dict:
    termo = termo.strip()
    if not termo:
        return {"sucesso": False, "resultados": [], "grupos": [], "fontes_ativas": [], "generica": False, "erro": "Informe um termo de busca."}

    serper_key = serper_api_key or os.getenv("SERPER_API_KEY")
    generica = eh_busca_generica(termo)
    indicados_ia = []

    tarefas = []
    with ThreadPoolExecutor(max_workers=6) as executor:
        if serper_key:
            tarefas.append(executor.submit(_buscar_via_serper_shopping, termo, serper_key, max_resultados))
            tarefas.append(executor.submit(_buscar_via_serper_lojas_diretas, termo, serper_key))
            tarefas.append(executor.submit(_buscar_via_serper_irati_pr, termo, serper_key))
            fut_ia = None
            if generica:
                tarefas.append(executor.submit(_buscar_via_serper_shopping, f"{termo} mais vendido", serper_key, 25))
                tarefas.append(executor.submit(_buscar_via_serper_mais_vendidos_comunidade, termo, serper_key))
                if gemini_api_key:
                    fut_ia = executor.submit(sugerir_produtos_ia, termo, gemini_api_key)

        tarefas.append(executor.submit(_buscar_via_mercadolivre_html, termo, 10))

        if fut_ia is not None:
            try:
                indicados_ia = fut_ia.result(timeout=8)
                for ind in indicados_ia:
                    tarefas.append(executor.submit(_buscar_via_serper_shopping, ind, serper_key, 8))
            except Exception:
                indicados_ia = []

        resultados_brutos: List[Dict] = []
        for fut in as_completed(tarefas):
            try:
                res = fut.result()
                if res:
                    resultados_brutos.extend(res)
            except Exception:
                continue

    if not resultados_brutos:
        return {
            "sucesso": False,
            "resultados": [],
            "grupos": [],
            "fontes_ativas": [],
            "generica": generica,
            "erro": "Nenhuma oferta encontrada para esse termo no momento.",
        }

    resultados_brutos.sort(key=lambda x: ("google.com" in x.get("url", ""), x["preco"]))

    limiar_texto = 0.70 if generica else 0.85
    resultados = filtrar_por_relevancia(termo, resultados_brutos, precisao_minima=limiar_texto)
    if not resultados:
        resultados = filtrar_por_relevancia(termo, resultados_brutos, precisao_minima=0.55)

    if not resultados:
        return {
            "sucesso": False,
            "resultados": [],
            "grupos": [],
            "fontes_ativas": [],
            "generica": generica,
            "erro": "Nenhum anúncio correspondeu exatamente ao termo pesquisado.",
        }

    if imagem_referencia_url or imagem_referencia_bytes:
        resultados = filtrar_por_similaridade_visual(
            resultados,
            imagem_referencia_url=imagem_referencia_url,
            imagem_referencia_bytes=imagem_referencia_bytes,
            limiar=0.56,
        )

    resultados.sort(key=lambda x: x["preco"])
    grupos = agrupar_ofertas_por_produto(resultados, ordenar_por_popularidade=generica)
    fontes_ativas = sorted({r["fonte"] for r in resultados})

    return {
        "sucesso": True,
        "resultados": resultados,
        "grupos": grupos,
        "fontes_ativas": fontes_ativas,
        "generica": generica,
        "indicados_ia": indicados_ia if (generica and gemini_api_key) else [],
        "erro": None,
    }


def ler_codigo_barras_foto(img_bytes: bytes) -> str:
    """Tenta ler código de barras (EAN-13/UPC) da foto enviada pela câmera."""
    try:
        import zxingcpp
        img = Image.open(BytesIO(img_bytes)).convert("RGB")
        resultados = zxingcpp.read_barcodes(img)
        for res in resultados:
            if res.text and res.text.strip().isdigit() and len(res.text.strip()) >= 8:
                return res.text.strip()
    except Exception:
        pass
    return ""


def checagem_rapida_monitorado(nome_produto: str, url: str = "", serper_api_key: str = "") -> Dict:
    """
    Checagem ultrarrápida (<= 4s) usada na atualização automática ao abrir a aba Monitorados.
    Evita downloads de imagens e histórico pesado para manter o app fluido no celular.
    """
    serper_key = serper_api_key or os.getenv("SERPER_API_KEY", "")
    if serper_key and nome_produto.strip():
        try:
            ofertas = _buscar_via_serper_shopping(nome_produto, serper_key, max_resultados=10)
            ofertas_rel = filtrar_por_relevancia(nome_produto, ofertas, precisao_minima=0.75) or ofertas
            if ofertas_rel:
                ofertas_rel.sort(key=lambda x: x["preco"])
                melhor = ofertas_rel[0]
                return {
                    "sucesso": True,
                    "preco": melhor["preco"],
                    "loja": melhor["loja"],
                    "url": melhor["url"],
                    "ofertas": ofertas_rel[:5],
                }
        except Exception:
            pass

    if url and "google.com" not in url:
        try:
            resp = _HTTP_SESSION.get(url, headers=HEADERS, timeout=3.5)
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "html.parser")
                preco = (
                    _extrair_preco_json_ld(soup)
                    or _extrair_preco_meta(soup)
                    or _extrair_preco_seletores(soup)
                    or _extrair_preco_scripts_json(resp.text)
                )
                if preco:
                    loja = urlparse(url).netloc.replace("www.", "")
                    return {"sucesso": True, "preco": preco, "loja": loja, "url": url, "ofertas": []}
        except Exception:
            pass

    return {"sucesso": False, "preco": None, "loja": "", "url": url, "ofertas": []}


def _eh_mesmo_produto_ou_monitorado(titulo: str, conjuntos_bloqueados: List[set]) -> bool:
    tokens_cand = set(_normalizar_tokens(titulo))
    if not tokens_cand:
        return False
    for bloqueado in conjuntos_bloqueados:
        if not bloqueado:
            continue
        inter = len(tokens_cand & bloqueado)
        menor_tam = min(len(tokens_cand), len(bloqueado))
        if menor_tam >= 2 and (inter / menor_tam) >= 0.60:
            return True
        if menor_tam == 1 and inter == 1:
            return True
    return False


def _gerar_termos_fallback_novos(nomes_monitorados: List[str]) -> List[str]:
    """Gera buscas de produtos novos e diferentes caso a IA não responda."""
    texto = " ".join(nomes_monitorados).lower()
    termos: List[str] = []
    mapa_categorias = [
        (["ventilador", "climatizador", "ar condicionado", "circulador"], [
            "circulador de ar mondial", "umidificador de ar ultrassônico", "climatizador de ar portátil",
            "ventilador de coluna silent", "torre de ventilação",
        ]),
        (["hidratante", "demaquilante", "creme", "protetor", "sabonete", "serum", "bioré", "bioderma", "cerave", "nivea"], [
            "protetor solar facial la roche", "sérum vitamina c principia", "água micelar bioderma",
            "gel de limpeza facial cerave", "hidratante corporal neutrogena", "protetor labial nivea",
        ]),
        (["travesseiro", "lençol", "edredom", "toalha", "colchão"], [
            "jogo de lençol 400 fios", "edredom dupla face casal", "capa protetora de colchão impermeável",
            "jogo de toalhas banho buddemeyer",
        ]),
        (["fone", "headset", "caixa de som", "mouse", "teclado", "ssd", "monitor", "celular"], [
            "fone bluetooth jbl wave", "power bank anker 10000mah", "caixa de som jbl go 4",
            "smartwatch amazfit bip", "carregador rápido usb-c baseus",
        ]),
    ]
    for chaves, sugestoes_cat in mapa_categorias:
        if any(c in texto for c in chaves):
            termos.extend(sugestoes_cat)

    gerais = [
        "cafeteira elétrica mondial", "air fryer philips walita", "garrafa térmica stanley",
        "escova secadora mondial", "ferro de passar a vapor philips", "aspirador de pó vertical",
        "smart lâmpada wi-fi positivo", "kit organizador cozinha", "panela de pressão elétrica",
        "liquidificador oster", "mouse sem fio logitech", "fone de ouvido bluetooth edifier",
    ]
    for g in gerais:
        if g not in termos:
            termos.append(g)
    return termos[:16]


def buscar_sugestoes_personalizadas(
    nomes_monitorados: List[str],
    serper_api_key: str = "",
    gemini_api_key: str = "",
) -> List[Dict]:
    """
    Gera rapidamente (<= 8s) pelo menos 10 sugestões de produtos NOVOS e DIFERENTES
    dos itens já monitorados, relacionados ao perfil do usuário e em promoção.
    """
    if not nomes_monitorados or not serper_api_key:
        return []

    conjuntos_monitorados = [set(_normalizar_tokens(n)) for n in nomes_monitorados if n.strip()]
    termos_busca: List[str] = []

    if gemini_api_key:
        lista_str = "; ".join(nomes_monitorados[:8])
        prompt = (
            f"O usuário monitora: ({lista_str}).\n"
            "Liste 6 termos curtos de busca (2 a 4 palavras cada) para encontrar produtos NOVOS, "
            "DIFERENTES e complementares ou concorrentes em promoção no Brasil.\n"
            "NÃO repita os nomes dos produtos monitorados.\n"
            "Responda APENAS com os 6 termos, um por linha, sem numeração."
        )
        try:
            url_gem = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
            resp_gem = requests.post(
                url_gem,
                json={"contents": [{"parts": [{"text": prompt}]}]},
                headers={"Content-Type": "application/json", "x-goog-api-key": gemini_api_key.strip()},
                timeout=4,
            )
            if resp_gem.status_code == 200:
                resp_txt = (
                    resp_gem.json()
                    .get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                    .strip()
                )
                candidatos = [
                    re.sub(r"^[\d\-\*•.\)\s]+", "", l).strip()
                    for l in resp_txt.splitlines()
                    if len(l.strip()) >= 4
                ]
                termos_busca = [
                    c for c in candidatos
                    if not _eh_mesmo_produto_ou_monitorado(c, conjuntos_monitorados)
                ][:6]
        except Exception:
            termos_busca = []

    if len(termos_busca) < 6:
        for t_fb in _gerar_termos_fallback_novos(nomes_monitorados):
            if not _eh_mesmo_produto_ou_monitorado(t_fb, conjuntos_monitorados) and t_fb not in termos_busca:
                termos_busca.append(t_fb)
            if len(termos_busca) >= 6:
                break

    ofertas_por_termo: List[Tuple[str, List[Dict]]] = []
    ex = ThreadPoolExecutor(max_workers=6)
    try:
        futs = {
            ex.submit(_buscar_via_serper_shopping, t, serper_api_key, 20, 5): t
            for t in termos_busca[:6]
        }
        try:
            for fut in as_completed(futs, timeout=6):
                termo_orig = futs[fut]
                try:
                    ofertas = fut.result(timeout=1)
                    if ofertas:
                        ofertas_por_termo.append((termo_orig, ofertas))
                except Exception:
                    continue
        except TimeoutError:
            pass
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    sugestoes: List[Dict] = []
    conjuntos_ja_sugeridos: List[set] = []

    # Seleciona em rodadas (round-robin) entre os termos para garantir variedade máxima e >= 10 itens
    for _rodada in range(4):
        for termo_orig, ofertas in ofertas_por_termo:
            ofertas_ord = sorted(ofertas, key=lambda x: x["preco"])
            precos = [o["preco"] for o in ofertas_ord]
            media_atual = round(sum(precos) / len(precos), 2) if precos else 0.0

            escolhido = None
            for of in ofertas_ord:
                titulo = of.get("titulo", "")
                if _eh_mesmo_produto_ou_monitorado(titulo, conjuntos_monitorados):
                    continue
                if _eh_mesmo_produto_ou_monitorado(titulo, conjuntos_ja_sugeridos):
                    continue
                escolhido = of
                break

            if escolhido:
                conjuntos_ja_sugeridos.append(set(_normalizar_tokens(escolhido["titulo"])))
                desconto_pct = (
                    round(((escolhido["preco"] - media_atual) / media_atual) * 100, 1)
                    if media_atual > 0
                    else 0.0
                )
                sugestoes.append(
                    {
                        "nome": escolhido["titulo"],
                        "termo_base": termo_orig,
                        "preco": escolhido["preco"],
                        "media_mercado": media_atual,
                        "desconto_pct": desconto_pct,
                        "loja": escolhido["loja"],
                        "url": escolhido["url"],
                        "imagem_url": escolhido.get("imagem_url", ""),
                        "nota": escolhido.get("nota"),
                        "avaliacoes": escolhido.get("avaliacoes", 0),
                        "ofertas": ofertas_ord[:5],
                    }
                )
            if len(sugestoes) >= 12:
                break
        if len(sugestoes) >= 12:
            break

    sugestoes.sort(key=lambda x: x["desconto_pct"])
    return sugestoes[:12]
