import base64
import html
import inspect
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from io import BytesIO

import requests
import streamlit as st
from dotenv import load_dotenv
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

import database
from database import (
    adicionar_produto,
    calcular_estatisticas,
    carregar_dados_exemplo,
    init_db,
    listar_produtos,
    registrar_preco,
    remover_produto,
)
from scraper import buscar_preco_url, buscar_precos_web, limpar_preco

try:
    from scraper import (
        buscar_historico_web,
        buscar_sugestoes_personalizadas,
        checagem_rapida_monitorado,
        gerar_dica_compra_ia,
        identificar_produto_por_foto,
    )
except ImportError:
    buscar_historico_web = None
    buscar_sugestoes_personalizadas = None
    checagem_rapida_monitorado = None
    gerar_dica_compra_ia = None
    identificar_produto_por_foto = None

load_dotenv()

_LOGO_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo_maisbarato.png")
_PAGE_ICON = _LOGO_PATH if os.path.exists(_LOGO_PATH) else "📉"

st.set_page_config(
    page_title="Mai$Barato",
    page_icon=_PAGE_ICON,
    layout="wide",
    initial_sidebar_state="collapsed",
)

if os.path.exists(_LOGO_PATH):
    with open(_LOGO_PATH, "rb") as _f_logo:
        _logo_b64 = base64.b64encode(_f_logo.read()).decode("utf-8")
    st.components.v1.html(
        f"""
        <script>
        (function() {{
            const doc = window.parent.document;
            const href = "data:image/png;base64,{_logo_b64}";
            ["apple-touch-icon", "icon"].forEach(rel => {{
                let link = doc.querySelector(`link[rel="${{rel}}"][data-mb="1"]`);
                if (!link) {{
                    link = doc.createElement("link");
                    link.rel = rel;
                    link.setAttribute("data-mb", "1");
                    doc.head.appendChild(link);
                }}
                link.href = href;
            }});
        }})();
        </script>
        """,
        height=0,
    )

@st.cache_resource
def _inicializar_banco_uma_vez():
    init_db()
    return True

_inicializar_banco_uma_vez()

# Nova Paleta: Azul Marinho Escuro (#0B1324 / #12203B), Azul Cobalto (#3D52A0), Azul Celeste (#8AB8D8) e Amarelo-Lima (#D2DE5A)
st.markdown(
    """
    <style>
    .stApp {
        background: radial-gradient(circle at 85% 0%, #1B315E 0%, #0B1324 48%, #070D19 100%);
        color: #F0F6FC;
    }
    .block-container, div[data-testid="stMainBlockContainer"] {
        padding-top: 4.6rem !important;
        padding-bottom: 3.2rem !important;
        max-width: 760px;
    }

    /* Cabeçalho e Logotipo Mai$Barato */
    .brand-header {
        display: flex;
        align-items: center;
        gap: 14px;
        padding: 12px 2px 16px 2px;
        margin-bottom: 6px;
        border-bottom: 1px solid rgba(138, 184, 216, 0.22);
    }
    .brand-title {
        font-size: 2.35rem;
        font-weight: 800;
        letter-spacing: -0.03em;
        line-height: 1.05;
        color: #FFFFFF;
    }
    .brand-dollar {
        color: #D2DE5A;
        text-shadow: 0 0 18px rgba(210, 222, 90, 0.45);
        font-weight: 900;
    }
    .brand-barato {
        color: #8AB8D8;
    }
    .brand-sub {
        font-size: 0.84rem;
        color: #8AB8D8;
        margin-top: 3px;
        letter-spacing: 0.01em;
    }

    html, body, .stApp {
        overflow-x: hidden !important;
        max-width: 100vw !important;
    }
    .block-container, div[data-testid="stMainBlockContainer"] {
        padding-left: 0.85rem !important;
        padding-right: 0.85rem !important;
        overflow-x: hidden !important;
        box-sizing: border-box !important;
    }

    /* Barra de navegação fixa em 1 linha, alinhada à largura da página */
    div[data-testid="stHorizontalBlock"]:has(.nav-pill-marker) {
        display: grid !important;
        grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
        gap: 4px !important;
        width: 100% !important;
        max-width: 100% !important;
        box-sizing: border-box !important;
        background: rgba(18, 32, 59, 0.92);
        padding: 4px;
        border-radius: 999px;
        border: 1px solid rgba(61, 82, 160, 0.45);
        margin-bottom: 14px;
    }
    div[data-testid="stHorizontalBlock"]:has(.nav-pill-marker) > div {
        width: 100% !important;
        min-width: 0 !important;
        max-width: 100% !important;
        flex: none !important;
        box-sizing: border-box !important;
    }
    div[data-testid="stHorizontalBlock"]:has(.nav-pill-marker) .stButton,
    div[data-testid="stHorizontalBlock"]:has(.nav-pill-marker) .stButton > button {
        width: 100% !important;
        min-width: 0 !important;
        max-width: 100% !important;
        box-sizing: border-box !important;
    }
    div[data-testid="stHorizontalBlock"]:has(.nav-pill-marker) button {
        min-height: 40px !important;
        height: 40px !important;
        padding: 4px 2px !important;
        font-size: clamp(0.66rem, 2.8vw, 0.84rem) !important;
        letter-spacing: -0.02em !important;
        white-space: nowrap !important;
        overflow: hidden !important;
        text-overflow: ellipsis !important;
    }
    div[data-testid="stHorizontalBlock"]:has(.nav-pill-marker) div[data-testid="stElementContainer"]:has(.nav-pill-marker),
    div[data-testid="stHorizontalBlock"]:has(.nav-pill-marker) div[data-testid="stElementContainer"]:has(.nav-ativo-marker),
    div[data-testid="stHorizontalBlock"]:has(.nav-pill-marker) div[data-testid="stMarkdownContainer"]:has(.nav-pill-marker),
    div[data-testid="stHorizontalBlock"]:has(.nav-pill-marker) div[data-testid="stMarkdownContainer"]:has(.nav-ativo-marker) {
        display: none !important;
        margin: 0 !important;
        padding: 0 !important;
    }
    div[data-testid="stHorizontalBlock"]:has(.nav-pill-marker) div:has(> div > div > .nav-ativo-marker) + div button,
    div[data-testid="stHorizontalBlock"]:has(.nav-pill-marker) div:has(> div > .nav-ativo-marker) + div button {
        background: linear-gradient(90deg, #3D52A0, #4F68C4) !important;
        border-color: #D2DE5A !important;
        color: #FFFFFF !important;
        box-shadow: 0 4px 12px rgba(61, 82, 160, 0.45);
    }

    /* Inputs e Barra de Busca */
    div[data-testid="stTextInput"] input,
    div[data-testid="stNumberInput"] input {
        border-radius: 999px !important;
        background: rgba(18, 32, 59, 0.96) !important;
        border: 1px solid rgba(138, 184, 216, 0.35) !important;
        color: #FFFFFF !important;
        padding: 12px 18px !important;
        min-height: 48px !important;
        font-size: 1rem !important;
    }
    div[data-testid="stTextInput"] input:focus {
        border-color: #D2DE5A !important;
        box-shadow: 0 0 0 2px rgba(210, 222, 90, 0.25) !important;
    }

    /* Cards & Containers */
    div[data-testid="stVerticalBlockBorderWrapper"] {
        background: linear-gradient(155deg, rgba(18, 32, 59, 0.92), rgba(11, 19, 36, 0.96));
        border: 1px solid rgba(61, 82, 160, 0.42) !important;
        border-radius: 18px !important;
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.38);
    }

    /* Expanders */
    details[data-testid="stExpander"] {
        background: rgba(18, 32, 59, 0.78) !important;
        border: 1px solid rgba(138, 184, 216, 0.25) !important;
        border-radius: 14px !important;
        overflow: hidden;
    }
    details[data-testid="stExpander"] summary {
        font-weight: 600 !important;
        color: #F0F6FC !important;
        min-height: 46px !important;
    }

    /* Botões em pílula >= 48px */
    .stButton > button, .stLinkButton > a {
        min-height: 48px !important;
        border-radius: 999px !important;
        border: 1px solid rgba(138, 184, 216, 0.38) !important;
        background: linear-gradient(90deg, rgba(61, 82, 160, 0.40), rgba(61, 82, 160, 0.22)) !important;
        color: #F0F6FC !important;
        font-weight: 600 !important;
        font-size: 0.95rem !important;
        transition: all 0.2s ease;
    }
    .stButton > button:hover, .stLinkButton > a:hover {
        background: linear-gradient(90deg, #3D52A0, #556FD1) !important;
        border-color: #D2DE5A !important;
        color: #FFFFFF !important;
    }

    /* Grade 2x2 de Métricas */
    .grid-2x2 {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 10px;
        margin: 10px 0 6px 0;
    }
    .metric-card {
        background: linear-gradient(145deg, rgba(61, 82, 160, 0.18), rgba(11, 19, 36, 0.92));
        border: 1px solid rgba(138, 184, 216, 0.28);
        border-top: 2px solid #D2DE5A;
        border-radius: 14px;
        padding: 12px 14px;
    }
    .metric-label {
        font-size: 0.76rem;
        color: #8AB8D8;
        margin-bottom: 3px;
        text-transform: uppercase;
        letter-spacing: 0.03em;
    }
    .metric-val {
        font-size: 1.22rem;
        font-weight: 800;
        color: #FFFFFF;
        line-height: 1.2;
    }
    .metric-sub {
        font-size: 0.74rem;
        color: #8AB8D8;
        opacity: 0.9;
        margin-top: 4px;
    }

    /* Badges */
    .badge-oportunidade {
        display: inline-block;
        font-size: 0.72rem;
        font-weight: 700;
        padding: 2px 9px;
        border-radius: 999px;
        margin-left: 6px;
        vertical-align: middle;
    }
    .badge-bom {
        background: rgba(210, 222, 90, 0.18);
        color: #D2DE5A;
        border: 1px solid rgba(210, 222, 90, 0.55);
    }
    .badge-caro {
        background: rgba(244, 63, 94, 0.20);
        color: #FB7185;
        border: 1px solid rgba(251, 113, 133, 0.45);
    }
    .badge-neutro {
        background: rgba(138, 184, 216, 0.18);
        color: #8AB8D8;
        border: 1px solid rgba(138, 184, 216, 0.40);
    }
    .badge-nota {
        display: inline-block;
        font-size: 0.74rem;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 999px;
        background: rgba(210, 222, 90, 0.16);
        color: #D2DE5A;
        border: 1px solid rgba(210, 222, 90, 0.45);
        margin-right: 6px;
    }
    .dica-ia {
        background: linear-gradient(90deg, rgba(61, 82, 160, 0.25), rgba(210, 222, 90, 0.08));
        border-left: 4px solid #D2DE5A;
        border-radius: 12px;
        padding: 12px 14px;
        margin: 8px 0 12px 0;
        font-size: 0.9rem;
        color: #F0F6FC;
    }
    section[data-testid="stSidebar"] {
        background: #080F1E !important;
        border-right: 1px solid rgba(138, 184, 216, 0.22);
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def formatar_brl(valor: float) -> str:
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def formatar_data_curta(data_str: str) -> str:
    if not data_str:
        return "-"
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(str(data_str)[:19], fmt)
            return dt.strftime("%d/%m/%Y %H:%M")
        except ValueError:
            continue
    return str(data_str)


def obter_chave_segura(nome: str) -> str:
    val_env = os.getenv(nome, "").strip()
    if val_env:
        return val_env
    try:
        return str(st.secrets.get(nome, "")).strip()
    except Exception:
        return ""


def processar_imagem_upload(arquivo_uploaded):
    """
    Padroniza imagens da câmera/galeria:
    - Corrige rotação EXIF
    - Converte para RGB 8-bit
    - Redimensiona para no máximo 1024x1024
    - Comprime em JPEG (qualidade 85) para evitar estouro de RAM e limite de API
    """
    img = Image.open(arquivo_uploaded)
    img = ImageOps.exif_transpose(img)
    if img.mode != "RGB":
        img = img.convert("RGB")
    img.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    img.save(buffer, format="JPEG", quality=85, optimize=True)
    return img, buffer.getvalue()


def _reduzir_imagem_ia(img_bytes: bytes) -> bytes:
    try:
        _, otimizados = processar_imagem_upload(BytesIO(img_bytes))
        return otimizados
    except Exception:
        return img_bytes


def reconhecer_foto_seguro(img_bytes: bytes, gemini_key: str) -> dict:
    if not img_bytes:
        return {"sucesso": False, "nome": "", "erro": "A imagem enviada veio vazia."}
    if not gemini_key:
        return {"sucesso": False, "nome": "", "erro": "Configure GEMINI_API_KEY nos Secrets ou no .env."}

    if identificar_produto_por_foto is not None:
        res = identificar_produto_por_foto(img_bytes, gemini_key)
        if res.get("sucesso"):
            return res

    # Tentativa direta com SDK google-genai ou REST x-goog-api-key
    img_otimizada = _reduzir_imagem_ia(img_bytes)
    prompt = (
        "Identifique o produto principal desta foto (marca, modelo e volume/tamanho se visível). "
        "Responda APENAS com o nome curto do produto para busca em lojas, sem explicações."
    )
    try:
        from google import genai
        client = genai.Client(api_key=gemini_key.strip())
        img_pil = Image.open(BytesIO(img_otimizada)).convert("RGB")
        for modelo in ("gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-2.5-flash"):
            try:
                r = client.models.generate_content(model=modelo, contents=[img_pil, prompt])
                if getattr(r, "text", None):
                    return {"sucesso": True, "nome": r.text.strip()[:100], "erro": None}
            except Exception:
                continue
    except ImportError:
        pass

    b64 = base64.b64encode(img_otimizada).decode("utf-8")
    headers = {"Content-Type": "application/json", "x-goog-api-key": gemini_key.strip()}
    payload = {
        "generationConfig": {"maxOutputTokens": 40, "temperature": 0.1},
        "contents": [{"parts": [{"text": prompt}, {"inline_data": {"mime_type": "image/jpeg", "data": b64}}]}],
    }
    for modelo in ("gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-2.5-flash"):
        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent",
                json=payload,
                headers=headers,
                timeout=30,
            )
            if resp.status_code == 404:
                continue
            resp.raise_for_status()
            texto = resp.json().get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "").strip()
            if texto:
                return {"sucesso": True, "nome": texto[:100], "erro": None}
        except requests.RequestException as exc:
            return {"sucesso": False, "nome": "", "erro": f"Erro ao analisar imagem: {exc}"}

    return {"sucesso": False, "nome": "", "erro": "Não foi possível identificar a foto automaticamente."}


def salvar_produto_seguro(nome: str, url: str, loja: str = "", preco_alvo=None, imagem_url: str = "") -> int:
    sig = inspect.signature(adicionar_produto)
    kwargs = {"loja": loja, "preco_alvo": preco_alvo}
    if "imagem_url" in sig.parameters:
        kwargs["imagem_url"] = imagem_url
    return adicionar_produto(nome, url, **kwargs)


def registrar_preco_seguro(
    produto_id: int,
    preco: float,
    fonte: str = "Web Scraping",
    url_oferta: str = "",
    coletado_em: str = "",
) -> int:
    sig = inspect.signature(registrar_preco)
    kwargs = {"fonte": fonte}
    if "url_oferta" in sig.parameters:
        kwargs["url_oferta"] = url_oferta
    if "coletado_em" in sig.parameters and coletado_em:
        kwargs["coletado_em"] = coletado_em
    return registrar_preco(produto_id, preco, **kwargs)


def atualizar_imagem_seguro(produto_id: int, imagem_url: str) -> None:
    fn = getattr(database, "atualizar_imagem_produto", None)
    if fn and imagem_url:
        fn(produto_id, imagem_url)


def checar_e_atualizar_media_seguro(url: str, nome_produto: str = "", imagem_referencia_url: str = "") -> dict:
    serper_key = obter_chave_segura("SERPER_API_KEY")
    sig = inspect.signature(buscar_preco_url)
    kwargs = {}
    if "nome_produto" in sig.parameters:
        kwargs["nome_produto"] = nome_produto
        kwargs["serper_api_key"] = serper_key
    if "imagem_referencia_url" in sig.parameters and imagem_referencia_url:
        kwargs["imagem_referencia_url"] = imagem_referencia_url

    res = buscar_preco_url(url, **kwargs)
    hist_web = []
    if buscar_historico_web and nome_produto and serper_key:
        hist_web = buscar_historico_web(nome_produto, serper_api_key=serper_key)
    res["historico_web"] = hist_web
    return res


@st.cache_data(ttl=120, show_spinner=False)
def _busca_texto_cacheada(
    termo: str,
    serper_key: str,
    serpapi_key: str,
    gemini_key: str,
    imagem_referencia_url: str = "",
) -> dict:
    sig = inspect.signature(buscar_precos_web)
    kwargs = {"serper_api_key": serper_key, "serpapi_key": serpapi_key}
    if "imagem_referencia_url" in sig.parameters and imagem_referencia_url:
        kwargs["imagem_referencia_url"] = imagem_referencia_url
    if "gemini_api_key" in sig.parameters and gemini_key:
        kwargs["gemini_api_key"] = gemini_key
    res = buscar_precos_web(termo, **kwargs)
    if res.get("sucesso") and res.get("generica") and gerar_dica_compra_ia and gemini_key:
        res["dica_ia"] = gerar_dica_compra_ia(termo, gemini_key)
    return res


def executar_busca_ao_vivo(
    termo: str,
    imagem_referencia_url: str = "",
    imagem_referencia_bytes: bytes = None,
) -> dict:
    serper_key = obter_chave_segura("SERPER_API_KEY")
    serpapi_key = obter_chave_segura("SERPAPI_KEY")
    gemini_key = obter_chave_segura("GEMINI_API_KEY")

    if not imagem_referencia_bytes:
        return _busca_texto_cacheada(termo.strip(), serper_key, serpapi_key, gemini_key, imagem_referencia_url)

    sig = inspect.signature(buscar_precos_web)
    kwargs = {"serper_api_key": serper_key, "serpapi_key": serpapi_key}
    if "imagem_referencia_url" in sig.parameters and imagem_referencia_url:
        kwargs["imagem_referencia_url"] = imagem_referencia_url
    if "imagem_referencia_bytes" in sig.parameters and imagem_referencia_bytes:
        kwargs["imagem_referencia_bytes"] = imagem_referencia_bytes
    if "gemini_api_key" in sig.parameters and gemini_key:
        kwargs["gemini_api_key"] = gemini_key

    res = buscar_precos_web(termo, **kwargs)
    if res.get("sucesso") and res.get("generica") and gerar_dica_compra_ia and gemini_key:
        res["dica_ia"] = gerar_dica_compra_ia(termo, gemini_key)
    return res


def calcular_badge_html(atual, media) -> str:
    if atual is None or media is None or media <= 0:
        return ""
    diff_pct = ((atual - media) / media) * 100
    if diff_pct <= -3.0:
        return f"<span class='badge-oportunidade badge-bom'>{diff_pct:+.1f}% vs média</span>"
    if diff_pct >= 5.0:
        return f"<span class='badge-oportunidade badge-caro'>{diff_pct:+.1f}% vs média</span>"
    return "<span class='badge-oportunidade badge-neutro'>Na média</span>"


def formatar_badge_avaliacao(nota, avaliacoes: int = 0) -> str:
    if not nota:
        return ""
    if avaliacoes and int(avaliacoes) > 0:
        return f"<span class='badge-nota'>⭐ {nota} ({int(avaliacoes)})</span>"
    return f"<span class='badge-nota'>⭐ {nota}</span>"


def render_cabecalho_produto(
    nome: str,
    subtitulo: str = "",
    imagem_url: str = "",
    tamanho: int = 56,
    badge_html: str = "",
    extra_badge_html: str = "",
) -> None:
    nome_seg = html.escape(nome)
    sub_seg = html.escape(subtitulo) if subtitulo else ""

    if imagem_url and str(imagem_url).startswith(("http://", "https://")):
        img_seg = html.escape(imagem_url, quote=True)
        bloco_img = (
            f"<img src='{img_seg}' alt='{nome_seg}' "
            f"style='width:{tamanho}px;height:{tamanho}px;object-fit:contain;"
            "border-radius:12px;background:#ffffff;padding:3px;flex-shrink:0;"
            "border:1px solid rgba(138,184,216,0.45);'/>"
        )
    else:
        bloco_img = (
            f"<div style='width:{tamanho}px;height:{tamanho}px;border-radius:12px;"
            "background:rgba(61,82,160,0.28);display:flex;align-items:center;"
            "justify-content:center;font-size:22px;flex-shrink:0;"
            "border:1px solid rgba(138,184,216,0.35);'>📉</div>"
        )

    sub_html = (
        f"<div style='font-size:0.86rem;color:#8AB8D8;margin-top:4px;'>{extra_badge_html}{sub_seg}{badge_html}</div>"
        if (sub_seg or badge_html or extra_badge_html)
        else ""
    )

    st.markdown(
        f"""
        <div style="display:flex;align-items:center;gap:12px;margin-bottom:8px;">
            {bloco_img}
            <div style="min-width:0;">
                <div style="font-weight:700;font-size:1.04rem;color:#FFFFFF;line-height:1.25;">{nome_seg}</div>
                {sub_html}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_metricas_2x2(stats: dict) -> None:
    atual = formatar_brl(stats["preco_atual"])
    media = formatar_brl(stats["media_historica"])
    minimo = formatar_brl(stats["preco_minimo"])
    maximo = formatar_brl(stats["preco_maximo"])
    data_min = formatar_data_curta(stats.get("data_menor_preco", ""))
    data_max = formatar_data_curta(stats.get("data_maior_preco", ""))
    badge = calcular_badge_html(stats["preco_atual"], stats["media_historica"])

    st.markdown(
        f"""
        <div class="grid-2x2">
            <div class="metric-card">
                <div class="metric-label">Preço Atual {badge}</div>
                <div class="metric-val">{atual}</div>
            </div>
            <div class="metric-card">
                <div class="metric-label">Média Histórica</div>
                <div class="metric-val">{media}</div>
            </div>
            <div class="metric-card">
                <div class="metric-label">Menor Preço</div>
                <div class="metric-val">{minimo}</div>
                <div class="metric-sub">📅 {html.escape(data_min)}</div>
            </div>
            <div class="metric-card">
                <div class="metric-label">Maior Preço</div>
                <div class="metric-val">{maximo}</div>
                <div class="metric-sub">📅 {html.escape(data_max)}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_cards_ofertas(ofertas: list) -> None:
    urls_vistas = set()
    for of in sorted(ofertas, key=lambda x: x["preco"]):
        u = of.get("url", "").strip()
        if u and u in urls_vistas:
            continue
        if u:
            urls_vistas.add(u)
        with st.container(border=True):
            st.markdown(f"**{of['loja']}** · **{formatar_brl(of['preco'])}**")
            st.caption(f"Fonte: {of.get('fonte', of['loja'])}")
            rotulo = "🔗 Ver no Google" if "google.com" in u else "🔗 Ir para a Loja"
            st.link_button(rotulo, u, use_container_width=True)


def render_lista_ofertas_expansiveis(ofertas: list) -> None:
    if not ofertas:
        return
    online = [o for o in ofertas if o.get("tipo_loja", "online") == "online"]
    fisicas = [o for o in ofertas if o.get("tipo_loja") == "fisica"]

    if online:
        with st.expander(f"🛒 Lojas Online ({len(online)})", expanded=False):
            _render_cards_ofertas(online)

    with st.expander(f"🏬 Lojas Físicas em Irati - PR ({len(fisicas)})", expanded=False):
        if fisicas:
            _render_cards_ofertas(fisicas)
        else:
            st.caption("Nenhuma oferta encontrada nas lojas físicas cadastradas de Irati - PR para este item.")


def registrar_busca_recente(termo: str) -> None:
    t = termo.strip()
    if not t:
        return
    hist = st.session_state.get("buscas_recentes", [])
    hist = [x for x in hist if x.lower() != t.lower()]
    hist.insert(0, t)
    st.session_state["buscas_recentes"] = hist[:4]


# --- SIDEBAR ---
with st.sidebar:
    st.subheader("⚡ Ações Rápidas")
    if st.button("🔄 Atualizar Todos os Preços", use_container_width=True):
        produtos = listar_produtos()
        if not produtos:
            st.info("Nenhum produto cadastrado.")
        else:
            progresso = st.progress(0)
            for idx, prod in enumerate(produtos):
                res = checar_e_atualizar_media_seguro(
                    prod["url"],
                    nome_produto=prod["nome"],
                    imagem_referencia_url=prod.get("imagem_url", ""),
                )
                if res.get("imagem_url") and not prod.get("imagem_url"):
                    atualizar_imagem_seguro(prod["id"], res["imagem_url"])
                if res.get("sucesso"):
                    registrar_preco_seguro(prod["id"], res["preco"], fonte=res.get("loja", "Ao Vivo"), url_oferta=prod["url"])
                progresso.progress((idx + 1) / len(produtos))
            st.toast("Preços atualizados!")
            st.rerun()

    if st.button("🧪 Carregar Dados de Exemplo", use_container_width=True):
        if carregar_dados_exemplo():
            st.toast("Exemplos carregados!")
            st.rerun()
        else:
            st.info("Já existem produtos cadastrados no banco.")


# --- LOGOTIPO MAI$BARATO (Azul Marinho + Azul Celeste + Amarelo-Lima) ---
st.markdown(
    """
    <div class="brand-header">
        <svg width="60" height="60" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg" style="flex-shrink:0;">
            <defs>
                <linearGradient id="mbNavy" x1="0" y1="0" x2="48" y2="48" gradientUnits="userSpaceOnUse">
                    <stop offset="0%" stop-color="#273B7A"/>
                    <stop offset="100%" stop-color="#3D52A0"/>
                </linearGradient>
            </defs>
            <rect width="48" height="48" rx="14" fill="url(#mbNavy)" stroke="#8AB8D8" stroke-opacity="0.35"/>
            <path d="M11 16L20 25L26 19L35 28" stroke="#FFFFFF" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>
            <path d="M27 29H36V20" stroke="#D2DE5A" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>
            <circle cx="35" cy="28" r="2.2" fill="#D2DE5A"/>
        </svg>
        <div>
            <div class="brand-title">Mai<span class="brand-dollar">$</span><span class="brand-barato">Barato</span></div>
            <div class="brand-sub">Comparador inteligente de preços · Online &amp; Irati-PR</div>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

if not obter_chave_segura("SERPER_API_KEY") or not obter_chave_segura("GEMINI_API_KEY"):
    st.info("🔐 Configure **SERPER_API_KEY** e **GEMINI_API_KEY** em **Settings > Secrets** no Streamlit Cloud (ou no `.env`).")

if "aba_atual" not in st.session_state:
    st.session_state["aba_atual"] = "🔍 Buscar"

c_n1, c_n2, c_n3 = st.columns(3)
with c_n1:
    ativo_cls = "nav-ativo-marker" if st.session_state["aba_atual"] == "🔍 Buscar" else ""
    st.markdown(f"<span class='nav-pill-marker {ativo_cls}'></span>", unsafe_allow_html=True)
    if st.button("🔍 Buscar", key="nav_buscar", use_container_width=True):
        st.session_state["aba_atual"] = "🔍 Buscar"
        st.rerun()
with c_n2:
    if st.session_state["aba_atual"] == "📊 Monitorados":
        st.markdown("<span class='nav-ativo-marker'></span>", unsafe_allow_html=True)
    if st.button("📊 Monitorados", key="nav_mon", use_container_width=True):
        st.session_state["aba_atual"] = "📊 Monitorados"
        st.rerun()
with c_n3:
    if st.session_state["aba_atual"] == "🔥 Sugestões":
        st.markdown("<span class='nav-ativo-marker'></span>", unsafe_allow_html=True)
    if st.button("🔥 Sugestões", key="nav_sug", use_container_width=True):
        st.session_state["aba_atual"] = "🔥 Sugestões"
        st.rerun()

aba_atual = st.session_state["aba_atual"]

if aba_atual != st.session_state.get("aba_anterior"):
    st.session_state["aba_anterior"] = aba_atual
    if aba_atual == "📊 Monitorados":
        st.session_state["precisa_atualizar_monitorados"] = True


# === ABA 1: BUSCAR ===
if aba_atual == "🔍 Buscar":
    termo_busca = st.text_input(
        "O que você procura?",
        placeholder="Ex: kit 2 travesseiros, Demaquilante Bioré...",
        label_visibility="collapsed",
    )
    pesquisar = st.button("🔍 Buscar no Mai$Barato", use_container_width=True)

    recentes = st.session_state.get("buscas_recentes", [])
    if recentes:
        st.caption("Buscas recentes:")
        cols_rec = st.columns(len(recentes))
        for i, rec in enumerate(recentes):
            with cols_rec[i]:
                if st.button(rec[:18], key=f"rec_{i}", use_container_width=True):
                    with st.spinner(f"Buscando '{rec}'..."):
                        res_busca = executar_busca_ao_vivo(rec)
                    st.session_state["ultima_busca"] = res_busca
                    st.session_state["busca_aberta_idx"] = None
                    st.rerun()

    # Busca por foto padronizada (EXIF + RGB + 1024px + HEIC + st.camera_input nativo + session_state)
    with st.expander("📷 Buscar por Foto (Câmera ou Galeria)", expanded=bool(st.session_state.get("foto_bytes_otimizados"))):
        foto_cam = st.camera_input("Tirar foto agora (não fecha a aba no celular)", key="cam_nativa_v3")
        foto_up = st.file_uploader(
            "Ou enviar foto da galeria (JPG, PNG, WEBP, HEIC)",
            type=["jpg", "jpeg", "png", "webp", "heic", "heif"],
            key="uploader_foto_v3",
        )
        arquivo_foto = foto_cam or foto_up

        if arquivo_foto is not None:
            try:
                _, bytes_otimizados = processar_imagem_upload(arquivo_foto)
                st.session_state["foto_bytes_otimizados"] = bytes_otimizados
            except Exception as exc:
                st.error(f"Detalhes do erro ao processar a imagem: {exc}")

        bytes_salvos = st.session_state.get("foto_bytes_otimizados")
        if bytes_salvos:
            c_prev, c_act = st.columns([1, 3])
            with c_prev:
                st.image(bytes_salvos, width=88)
            with c_act:
                if st.button("✨ Identificar Foto e Buscar", key="btn_foto_up_v3", use_container_width=True):
                    try:
                        gemini_key = obter_chave_segura("GEMINI_API_KEY")
                        with st.spinner("Identificando produto na foto..."):
                            id_res = reconhecer_foto_seguro(bytes_salvos, gemini_key)
                        if id_res["sucesso"]:
                            termo_foto = id_res["nome"]
                            registrar_busca_recente(termo_foto)
                            with st.spinner(f"Buscando '{termo_foto}'..."):
                                res_busca = executar_busca_ao_vivo(termo_foto)
                            res_busca["termo_identificado"] = termo_foto
                            st.session_state["ultima_busca"] = res_busca
                            st.session_state["busca_aberta_idx"] = None
                            st.session_state["foto_bytes_otimizados"] = None
                            st.rerun()
                        else:
                            st.error(f"Detalhes do erro: {id_res['erro']}")
                    except Exception as exc:
                        st.error(f"Detalhes do erro na busca por foto: {exc}")
                if st.button("Limpar foto", key="btn_limpar_foto", use_container_width=True):
                    st.session_state["foto_bytes_otimizados"] = None
                    st.rerun()

    if pesquisar and termo_busca.strip():
        registrar_busca_recente(termo_busca)
        with st.spinner("Buscando no Google Shopping, mais vendidos e Irati/PR..."):
            res_busca = executar_busca_ao_vivo(termo_busca)
        st.session_state["ultima_busca"] = res_busca
        st.session_state["busca_aberta_idx"] = None

    res_salvo = st.session_state.get("ultima_busca")
    if res_salvo:
        if not res_salvo["sucesso"]:
            st.warning(res_salvo["erro"])
        else:
            grupos = res_salvo.get("grupos", [])
            eh_gen = res_salvo.get("generica", False)
            termo_id = res_salvo.get("termo_identificado")
            aviso_ord = "Melhores avaliações e indicações de IA" if eh_gen else "Menor preço"
            if termo_id:
                st.success(f"📷 **{termo_id}** · {len(grupos)} resultado(s)")
            else:
                st.success(f"{len(grupos)} produto(s) · {aviso_ord}")

            if res_salvo.get("indicados_ia") or res_salvo.get("dica_ia"):
                itens_ia = ""
                if res_salvo.get("indicados_ia"):
                    nomes_ia = ", ".join(html.escape(x) for x in res_salvo["indicados_ia"])
                    itens_ia = f"<div><strong>✨ Recomendações incluídas na busca:</strong> {nomes_ia}</div>"
                dica_txt = f"<div style='margin-top:4px;'><strong>💡 Dica:</strong> {html.escape(res_salvo['dica_ia'])}</div>" if res_salvo.get("dica_ia") else ""
                st.markdown(f"<div class='dica-ia'>{itens_ia}{dica_txt}</div>", unsafe_allow_html=True)

            if "busca_aberta_idx" not in st.session_state:
                st.session_state["busca_aberta_idx"] = None

            for idx, grupo in enumerate(grupos):
                melhor_oferta = grupo["ofertas"][0]
                qtd_on = len(grupo.get("ofertas_online", []))
                qtd_fis = len(grupo.get("ofertas_fisicas", []))
                aberto_busca = st.session_state["busca_aberta_idx"] == idx

                extra_badge = formatar_badge_avaliacao(grupo.get("nota"), grupo.get("avaliacoes", 0))
                if not extra_badge and grupo.get("recomendado"):
                    extra_badge = "<span class='badge-nota'>🏆 Popular</span>"

                with st.container(border=True):
                    subtitulo_clean = f"A partir de {formatar_brl(grupo['menor_preco'])}"
                    render_cabecalho_produto(
                        grupo["nome"],
                        subtitulo_clean,
                        grupo.get("imagem_url", ""),
                        tamanho=56,
                        extra_badge_html=extra_badge,
                    )

                    label_busca_btn = "🔼 Recolher" if aberto_busca else "🔽 Ver preços e ofertas"
                    if st.button(label_busca_btn, key=f"tog_b_{idx}", use_container_width=True):
                        st.session_state["busca_aberta_idx"] = None if aberto_busca else idx
                        st.rerun()

                    if aberto_busca:
                        st.caption(f"Média: {formatar_brl(grupo['media_ofertas'])} · {qtd_on} online · {qtd_fis} Irati - PR")

                        if st.button("➕ Monitorar Produto", key=f"mon_grp_{idx}", use_container_width=True):
                            if "imagens_cache" not in st.session_state:
                                st.session_state["imagens_cache"] = {}
                            if grupo.get("imagem_url"):
                                st.session_state["imagens_cache"][grupo["nome"]] = grupo["imagem_url"]

                            pid = salvar_produto_seguro(
                                nome=grupo["nome"],
                                url=melhor_oferta["url"],
                                loja=melhor_oferta["loja"],
                                imagem_url=grupo.get("imagem_url", ""),
                            )
                            st.session_state[f"ofertas_ao_vivo_{pid}"] = grupo["ofertas"]
                            agora_lote = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            for of in reversed(sorted(grupo["ofertas"], key=lambda x: x["preco"])):
                                registrar_preco_seguro(pid, of["preco"], fonte=of["loja"], url_oferta=of["url"], coletado_em=agora_lote)
                            if buscar_historico_web:
                                serper_key = obter_chave_segura("SERPER_API_KEY")
                                for hw in buscar_historico_web(grupo["nome"], serper_api_key=serper_key):
                                    registrar_preco_seguro(pid, hw["preco"], fonte=hw["fonte"], url_oferta=hw["url"], coletado_em=hw["data"])
                            st.toast(f"'{grupo['nome'][:30]}' salvo em Monitorados!")
                            st.rerun()

                        render_lista_ofertas_expansiveis(grupo["ofertas"])


# === ABA 2: MONITORADOS ===
elif aba_atual == "📊 Monitorados":
    agora_ts = time.time()
    ultimo_auto_ts = st.session_state.get("ultimo_auto_ts", 0)
    if st.session_state.pop("precisa_atualizar_monitorados", False) and (agora_ts - ultimo_auto_ts > 90):
        prods_auto = listar_produtos()
        if prods_auto:
            serper_key_auto = obter_chave_segura("SERPER_API_KEY")
            with st.spinner("Atualizando preços rapidamente..."):
                def _atualizar_um(prod):
                    if checagem_rapida_monitorado is not None:
                        return prod["id"], checagem_rapida_monitorado(prod["nome"], prod["url"], serper_key_auto)
                    return prod["id"], checar_e_atualizar_media_seguro(prod["url"], nome_produto=prod["nome"])

                with ThreadPoolExecutor(max_workers=min(6, len(prods_auto))) as ex:
                    futs = [ex.submit(_atualizar_um, p) for p in prods_auto]
                    agora_lote = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    for fut in as_completed(futs):
                        try:
                            pid_res, res = fut.result()
                            if res.get("sucesso"):
                                ofertas_r = res.get("ofertas") or res.get("ofertas_encontradas") or []
                                if ofertas_r:
                                    st.session_state[f"ofertas_ao_vivo_{pid_res}"] = ofertas_r
                                    for of in reversed(sorted(ofertas_r[:4], key=lambda x: x["preco"])):
                                        registrar_preco_seguro(pid_res, of["preco"], fonte=of["loja"], url_oferta=of["url"], coletado_em=agora_lote)
                                else:
                                    registrar_preco_seguro(pid_res, res["preco"], fonte=res.get("loja", "Ao Vivo"), url_oferta=res.get("url", ""), coletado_em=agora_lote)
                        except Exception:
                            continue
            st.session_state["ultimo_auto_ts"] = time.time()
            st.toast("Preços atualizados!")

    with st.expander("➕ Adicionar Produto por URL", expanded=False):
        with st.form("form_novo_produto_mobile", clear_on_submit=True):
            nome_input = st.text_input("Nome do produto", placeholder="Ex: SSD NVMe 1TB")
            url_input = st.text_input("URL da loja", placeholder="https://...")
            loja_input = st.text_input("Loja (opcional)", placeholder="Ex: Amazon, Kabum")
            img_input = st.text_input("URL da foto (opcional)", placeholder="https://...")
            alvo_input = st.number_input("Preço-alvo (R$, opcional)", min_value=0.0, step=10.0, value=0.0)
            submitted = st.form_submit_button("Salvar Produto", use_container_width=True)

            if submitted:
                if not nome_input.strip() or not url_input.strip():
                    st.error("Preencha nome e URL.")
                else:
                    alvo = alvo_input if alvo_input > 0 else None
                    with st.spinner("Consultando preço e histórico..."):
                        res_url = checar_e_atualizar_media_seguro(url_input, nome_produto=nome_input, imagem_referencia_url=img_input.strip())
                    img_final = img_input.strip() or res_url.get("imagem_url", "")
                    pid = salvar_produto_seguro(nome=nome_input, url=url_input, loja=loja_input, preco_alvo=alvo, imagem_url=img_final)
                    for hw in res_url.get("historico_web", []):
                        registrar_preco_seguro(pid, hw["preco"], fonte=hw["fonte"], url_oferta=hw["url"], coletado_em=hw["data"])
                    if res_url["sucesso"]:
                        registrar_preco_seguro(pid, res_url["preco"], fonte=loja_input.strip() or res_url["loja"], url_oferta=url_input)
                        st.toast(f"Salvo! Preço: {formatar_brl(res_url['preco'])}")
                    else:
                        st.toast("Produto salvo!")
                    st.rerun()

    produtos = listar_produtos()

    if not produtos:
        st.info("Nenhum produto monitorado ainda. Busque na aba **🔍 Buscar** ou adicione uma URL acima.")
    else:
        if "produto_aberto_id" not in st.session_state:
            st.session_state["produto_aberto_id"] = None

        for p in produtos:
            atual = p.get("ultimo_preco")
            media = p.get("media_historica")
            img_cache = st.session_state.get("imagens_cache", {}).get(p["nome"], "")
            img_final = p.get("imagem_url") or img_cache
            aberto = st.session_state["produto_aberto_id"] == p["id"]

            with st.container(border=True):
                preco_resumo = formatar_brl(atual) if atual is not None else "Sem preço"
                badge_card = calcular_badge_html(atual, media)
                render_cabecalho_produto(p["nome"], preco_resumo, img_final, tamanho=54, badge_html=badge_card)

                label_btn = "🔼 Recolher" if aberto else "🔽 Ver detalhes"
                if st.button(label_btn, key=f"toggle_{p['id']}", use_container_width=True):
                    st.session_state["produto_aberto_id"] = None if aberto else p["id"]
                    st.rerun()

                if aberto:
                    stats = calcular_estatisticas(p["id"])

                    if st.button("🔄 Checar Ao Vivo e Atualizar Média", key=f"chk_{p['id']}", use_container_width=True):
                        with st.spinner("Consultando lojas online, Irati/PR e histórico na web..."):
                            res = checar_e_atualizar_media_seguro(p["url"], nome_produto=p["nome"], imagem_referencia_url=img_final)
                        if res.get("imagem_url") and not img_final:
                            atualizar_imagem_seguro(p["id"], res["imagem_url"])

                        for hw in res.get("historico_web", []):
                            registrar_preco_seguro(p["id"], hw["preco"], fonte=hw["fonte"], url_oferta=hw["url"], coletado_em=hw["data"])

                        ofertas_enc = res.get("ofertas_encontradas", [])
                        if ofertas_enc:
                            st.session_state[f"ofertas_ao_vivo_{p['id']}"] = ofertas_enc
                            agora_lote = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            for of in reversed(sorted(ofertas_enc[:5], key=lambda x: x["preco"])):
                                registrar_preco_seguro(p["id"], of["preco"], fonte=of["loja"], url_oferta=of["url"], coletado_em=agora_lote)
                            st.toast(f"Atualizado! {len(ofertas_enc)} loja(s) encontrada(s).")
                            st.rerun()
                        elif res["sucesso"]:
                            registrar_preco_seguro(p["id"], res["preco"], fonte=res["loja"] or p.get("loja") or "Ao Vivo", url_oferta=p["url"])
                            st.toast(f"Novo preço: {formatar_brl(res['preco'])}")
                            st.rerun()
                        else:
                            st.warning(res["erro"])

                    if stats["total_registros"] > 0:
                        render_metricas_2x2(stats)
                        st.caption(f"Base: {stats['total_registros']} coleta(s) · Última: {formatar_data_curta(stats['ultima_atualizacao'])}")
                    else:
                        st.info("Sem registros ainda. Clique em **🔄 Checar Ao Vivo e Atualizar Média**.")

                    ofertas_salvas = st.session_state.get(f"ofertas_ao_vivo_{p['id']}", [])
                    if ofertas_salvas:
                        st.divider()
                        render_lista_ofertas_expansiveis(ofertas_salvas)

                    st.write("")
                    if st.button("🗑️ Excluir Produto", key=f"del_{p['id']}", use_container_width=True):
                        remover_produto(p["id"])
                        st.session_state["produto_aberto_id"] = None
                        st.toast("Produto removido.")
                        st.rerun()


# === ABA 3: SUGESTÕES DINÂMICAS E PROMOÇÕES ===
elif aba_atual == "🔥 Sugestões":
    st.subheader("Promoções e Sugestões para Você")
    st.caption("Lista dinâmica gerada a partir dos seus produtos monitorados, destacando quedas históricas e ofertas relacionadas.")

    produtos_mon = listar_produtos()
    if not produtos_mon:
        st.info("Adicione pelo menos 1 produto em **📊 Monitorados** para receber sugestões personalizadas de promoções.")
    else:
        st.markdown("#### ✨ Produtos Recomendados em Promoção para Você")
        assinatura_mon = ("v3_fast", tuple(p["id"] for p in produtos_mon))

        atualizar_sug = st.button("🔄 Buscar Novas Promoções Baseadas nos Monitorados", use_container_width=True)

        if atualizar_sug or st.session_state.get("sugestoes_assinatura") != assinatura_mon:
            serper_key = obter_chave_segura("SERPER_API_KEY")
            gemini_key = obter_chave_segura("GEMINI_API_KEY")
            if not serper_key:
                st.warning("Configure a chave SERPER_API_KEY nos Secrets para buscar promoções.")
            elif buscar_sugestoes_personalizadas is not None:
                try:
                    with st.spinner("Buscando ofertas novas para você..."):
                        lista_sug = buscar_sugestoes_personalizadas(
                            [p["nome"] for p in produtos_mon],
                            serper_api_key=serper_key,
                            gemini_api_key=gemini_key,
                        )
                    st.session_state["sugestoes_lista"] = lista_sug
                    if lista_sug:
                        st.session_state["sugestoes_assinatura"] = assinatura_mon
                except Exception as exc:
                    st.error(f"Erro ao carregar sugestões: {exc}")

        sugestoes = st.session_state.get("sugestoes_lista", [])
        if not sugestoes:
            st.info("Toque em **🔄 Buscar Novas Promoções** para carregar recomendações baseadas nos seus itens.")
        else:
            for idx, sug in enumerate(sugestoes):
                badge_desc = (
                    f"<span class='badge-oportunidade badge-bom'>{sug['desconto_pct']:+.1f}% vs mercado</span>"
                    if sug.get("desconto_pct", 0) < -3.0
                    else ""
                )
                extra_b = formatar_badge_avaliacao(sug.get("nota"), sug.get("avaliacoes", 0))
                with st.container(border=True):
                    render_cabecalho_produto(
                        sug["nome"],
                        f"{formatar_brl(sug['preco'])} em {sug['loja']}",
                        sug.get("imagem_url", ""),
                        tamanho=56,
                        badge_html=badge_desc,
                        extra_badge_html=extra_b,
                    )
                    c1, c2 = st.columns(2)
                    with c1:
                        st.link_button("🔗 Abrir Oferta", sug["url"], use_container_width=True)
                    with c2:
                        if st.button("➕ Monitorar", key=f"mon_sug_{idx}", use_container_width=True):
                            pid = salvar_produto_seguro(
                                nome=sug["nome"],
                                url=sug["url"],
                                loja=sug["loja"],
                                imagem_url=sug.get("imagem_url", ""),
                            )
                            for of in sug.get("ofertas", []):
                                registrar_preco_seguro(pid, of["preco"], fonte=of["loja"], url_oferta=of["url"])
                            st.toast(f"'{sug['nome'][:30]}' adicionado aos Monitorados!")
                            st.rerun()
