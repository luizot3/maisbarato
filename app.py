import base64
import html
import inspect
import os
from datetime import datetime
from io import BytesIO

from PIL import Image

import requests
import streamlit as st
from dotenv import load_dotenv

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
    from scraper import buscar_historico_web
except ImportError:
    buscar_historico_web = None

try:
    from scraper import gerar_dica_compra_ia, identificar_produto_por_foto
except ImportError:
    identificar_produto_por_foto = None
    gerar_dica_compra_ia = None

load_dotenv()

st.set_page_config(
    page_title="Rastreador de Preços",
    page_icon="🏷️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

init_db()

# Visual escuro mobile-first inspirado no app do Nubank (alvos de toque >= 48px)
st.markdown(
    """
    <style>
    .stApp {
        background: radial-gradient(circle at top right, #1D1030 0%, #0D0A14 48%, #09070E 100%);
        color: #F5F3FF;
    }
    .block-container {
        padding-top: 1.4rem !important;
        padding-bottom: 3rem !important;
        max-width: 780px;
    }
    div[data-testid="stVerticalBlockBorderWrapper"] {
        background: linear-gradient(145deg, rgba(30, 22, 48, 0.92), rgba(20, 15, 32, 0.96));
        border: 1px solid rgba(168, 85, 247, 0.28) !important;
        border-radius: 16px !important;
        box-shadow: 0 6px 20px rgba(0, 0, 0, 0.35);
    }
    .stButton > button, .stLinkButton > a {
        min-height: 48px !important;
        border-radius: 999px !important;
        border: 1px solid rgba(168, 85, 247, 0.45) !important;
        background: linear-gradient(90deg, rgba(138, 5, 190, 0.28), rgba(168, 85, 247, 0.18)) !important;
        color: #F5F3FF !important;
        font-weight: 600 !important;
        font-size: 0.95rem !important;
        transition: all 0.2s ease;
    }
    .stButton > button:hover, .stLinkButton > a:hover {
        background: linear-gradient(90deg, #8A05BE, #A855F7) !important;
        border-color: #C084FC !important;
        color: #FFFFFF !important;
    }
    .grid-2x2 {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 10px;
        margin: 10px 0 6px 0;
    }
    .metric-card {
        background: rgba(138, 5, 190, 0.12);
        border: 1px solid rgba(168, 85, 247, 0.30);
        border-radius: 14px;
        padding: 12px 14px;
    }
    .metric-label {
        font-size: 0.78rem;
        color: #C4B5FD;
        margin-bottom: 3px;
    }
    .metric-val {
        font-size: 1.18rem;
        font-weight: 700;
        color: #FFFFFF;
        line-height: 1.2;
    }
    .metric-sub {
        font-size: 0.74rem;
        color: #DDD6FE;
        opacity: 0.85;
        margin-top: 4px;
    }
    .badge-oportunidade {
        display: inline-block;
        font-size: 0.73rem;
        font-weight: 700;
        padding: 2px 9px;
        border-radius: 999px;
        margin-left: 6px;
        vertical-align: middle;
    }
    .badge-bom {
        background: rgba(16, 185, 129, 0.20);
        color: #34D399;
        border: 1px solid rgba(52, 211, 153, 0.45);
    }
    .badge-caro {
        background: rgba(244, 63, 94, 0.20);
        color: #FB7185;
        border: 1px solid rgba(251, 113, 133, 0.45);
    }
    .badge-neutro {
        background: rgba(168, 85, 247, 0.22);
        color: #DDD6FE;
        border: 1px solid rgba(192, 132, 252, 0.45);
    }
    .badge-nota {
        display: inline-block;
        font-size: 0.75rem;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 999px;
        background: rgba(251, 191, 36, 0.16);
        color: #FCD34D;
        border: 1px solid rgba(252, 211, 77, 0.4);
        margin-right: 6px;
    }
    .dica-ia {
        background: rgba(138, 5, 190, 0.18);
        border-left: 4px solid #A855F7;
        border-radius: 10px;
        padding: 10px 14px;
        margin: 8px 0 12px 0;
        font-size: 0.9rem;
        color: #EDE9FE;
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


def _reduzir_imagem_ia(img_bytes: bytes) -> bytes:
    """Reduz fotos pesadas da câmera do celular para envio rápido (máx 1024px)."""
    try:
        img = Image.open(BytesIO(img_bytes)).convert("RGB")
        img.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=85, optimize=True)
        return buf.getvalue()
    except Exception:
        return img_bytes


def reconhecer_foto_seguro(img_bytes: bytes, gemini_key: str) -> dict:
    if not gemini_key:
        return {"sucesso": False, "nome": "", "erro": "Configure GEMINI_API_KEY nos Secrets ou no .env."}

    img_otimizada = _reduzir_imagem_ia(img_bytes)
    mime = "image/jpeg"
    b64 = base64.b64encode(img_otimizada).decode("utf-8")
    headers = {"Content-Type": "application/json", "x-goog-api-key": gemini_key.strip()}
    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            "Identifique o produto principal desta foto (marca, modelo e tamanho/capacidade se visível) "
                            "para pesquisar o preço. Responda APENAS com o nome curto do produto."
                        )
                    },
                    {"inline_data": {"mime_type": mime, "data": b64}},
                ]
            }
        ]
    }
    modelos = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-2.5-flash"]
    for modelo in modelos:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=35)
            if resp.status_code == 404:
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
                return {"sucesso": True, "nome": texto[:100], "erro": None}
        except requests.RequestException as exc:
            return {"sucesso": False, "nome": "", "erro": f"Erro ao analisar imagem: {exc}"}

    # Autodescoberta de modelos ativos na conta via GET /v1beta/models
    try:
        r_list = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers=headers,
            timeout=10,
        )
        if r_list.status_code == 200:
            modelos_api = [
                m["name"].replace("models/", "")
                for m in r_list.json().get("models", [])
                if "generateContent" in (m.get("supportedGenerationMethods") or [])
            ]
            modelos_api.sort(key=lambda n: ("flash" not in n.lower(), n))
            for mod in modelos_api[:4]:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{mod}:generateContent"
                resp = requests.post(url, json=payload, headers=headers, timeout=35)
                if resp.status_code == 200:
                    texto = (
                        resp.json()
                        .get("candidates", [{}])[0]
                        .get("content", {})
                        .get("parts", [{}])[0]
                        .get("text", "")
                        .strip()
                    )
                    if texto:
                        return {"sucesso": True, "nome": texto[:100], "erro": None}
    except Exception:
        pass

    return {"sucesso": False, "nome": "", "erro": "Nenhum modelo Gemini ativo respondeu (404)."}


def salvar_produto_seguro(
    nome: str,
    url: str,
    loja: str = "",
    preco_alvo=None,
    imagem_url: str = "",
) -> int:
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


def checar_e_atualizar_media_seguro(
    url: str,
    nome_produto: str = "",
    imagem_referencia_url: str = "",
) -> dict:
    serper_key = obter_chave_segura("SERPER_API_KEY")
    sig = inspect.signature(buscar_preco_url)
    kwargs = {}
    if "nome_produto" in sig.parameters:
        kwargs["nome_produto"] = nome_produto
        kwargs["serper_api_key"] = serper_key
    if "imagem_referencia_url" in sig.parameters and imagem_referencia_url:
        kwargs["imagem_referencia_url"] = imagem_referencia_url

    res = buscar_preco_url(url, **kwargs)

    if "ofertas_encontradas" not in res:
        ofertas = []
        if res["sucesso"]:
            ofertas.append({"loja": res["loja"], "preco": res["preco"], "url": url, "fonte": "URL Direta"})
        if nome_produto:
            busca = executar_busca_ao_vivo(nome_produto, imagem_referencia_url=imagem_referencia_url)
            if busca["sucesso"] and busca["resultados"]:
                ofertas.extend(busca["resultados"])
                if not res["sucesso"]:
                    melhor = busca["resultados"][0]
                    res = {
                        "sucesso": True,
                        "preco": melhor["preco"],
                        "titulo": nome_produto,
                        "loja": melhor["loja"],
                        "imagem_url": melhor.get("imagem_url", ""),
                        "erro": None,
                    }
        res["ofertas_encontradas"] = ofertas

    hist_web = []
    if buscar_historico_web and nome_produto and serper_key:
        hist_web = buscar_historico_web(nome_produto, serper_api_key=serper_key)
    res["historico_web"] = hist_web
    return res


def executar_busca_ao_vivo(
    termo: str,
    imagem_referencia_url: str = "",
    imagem_referencia_bytes: bytes = None,
) -> dict:
    serper_key = obter_chave_segura("SERPER_API_KEY")
    serpapi_key = obter_chave_segura("SERPAPI_KEY")
    gemini_key = obter_chave_segura("GEMINI_API_KEY")

    sig = inspect.signature(buscar_precos_web)
    if "serper_api_key" in sig.parameters:
        kwargs = {
            "serper_api_key": serper_key,
            "serpapi_key": serpapi_key,
        }
        if "gemini_api_key" in sig.parameters and gemini_key:
            kwargs["gemini_api_key"] = gemini_key
        if "imagem_referencia_url" in sig.parameters and imagem_referencia_url:
            kwargs["imagem_referencia_url"] = imagem_referencia_url
        if "imagem_referencia_bytes" in sig.parameters and imagem_referencia_bytes:
            kwargs["imagem_referencia_bytes"] = imagem_referencia_bytes
        res = buscar_precos_web(termo, **kwargs)
        if "grupos" in res:
            if res.get("sucesso") and res.get("generica") and gerar_dica_compra_ia and gemini_key:
                res["dica_ia"] = gerar_dica_compra_ia(termo, gemini_key)
            return res

    if not serper_key:
        return {
            "sucesso": False,
            "resultados": [],
            "grupos": [],
            "fontes_ativas": [],
            "generica": False,
            "erro": "Chave SERPER_API_KEY não configurada. Adicione em Settings > Secrets ou no .env.",
        }

    try:
        resp = requests.post(
            "https://google.serper.dev/shopping",
            json={"q": termo.strip(), "gl": "br", "hl": "pt-br", "num": 40},
            headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
            timeout=12,
        )
        resp.raise_for_status()
        data = resp.json()
        resultados = []
        for item in data.get("shopping", [])[:40]:
            preco_val = limpar_preco(str(item.get("price", "")))
            link = item.get("link") or ""
            img = item.get("imageUrl") or item.get("thumbnailUrl") or item.get("thumbnail") or ""
            if preco_val and link:
                resultados.append(
                    {
                        "titulo": str(item.get("title", termo))[:100],
                        "preco": preco_val,
                        "loja": item.get("source") or "Google Shopping",
                        "url": link,
                        "imagem_url": img,
                        "tipo_loja": "online",
                        "nota": item.get("rating"),
                        "avaliacoes": item.get("ratingCount") or 0,
                        "fonte": "Google Shopping",
                    }
                )
        resultados.sort(key=lambda x: x["preco"])
        if not resultados:
            return {"sucesso": False, "resultados": [], "grupos": [], "fontes_ativas": [], "generica": False, "erro": "Nenhuma oferta encontrada."}

        grupos_map = {}
        for of in resultados:
            chave = " ".join(of["titulo"].lower().split())
            if chave not in grupos_map:
                grupos_map[chave] = {
                    "nome": of["titulo"],
                    "imagem_url": of["imagem_url"],
                    "ofertas": [],
                }
            grupos_map[chave]["ofertas"].append(of)
            if not grupos_map[chave]["imagem_url"] and of["imagem_url"]:
                grupos_map[chave]["imagem_url"] = of["imagem_url"]

        grupos = []
        for g in grupos_map.values():
            precos = [o["preco"] for o in g["ofertas"]]
            notas = [float(o["nota"]) for o in g["ofertas"] if o.get("nota")]
            avals = [int(o["avaliacoes"]) for o in g["ofertas"] if o.get("avaliacoes")]
            grupos.append(
                {
                    "nome": g["nome"],
                    "imagem_url": g["imagem_url"],
                    "menor_preco": min(precos),
                    "maior_preco": max(precos),
                    "media_ofertas": round(sum(precos) / len(precos), 2),
                    "nota": round(max(notas), 1) if notas else None,
                    "avaliacoes": max(avals) if avals else 0,
                    "fontes": sorted({o["fonte"] for o in g["ofertas"]}),
                    "ofertas": g["ofertas"],
                    "ofertas_online": g["ofertas"],
                    "ofertas_fisicas": [],
                }
            )
        grupos.sort(key=lambda x: x["menor_preco"])
        return {
            "sucesso": True,
            "resultados": resultados,
            "grupos": grupos,
            "fontes_ativas": ["Google Shopping"],
            "generica": False,
            "erro": None,
        }
    except requests.RequestException as exc:
        return {"sucesso": False, "resultados": [], "grupos": [], "fontes_ativas": [], "generica": False, "erro": f"Erro ao consultar: {exc}"}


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
            "border:1px solid rgba(168,85,247,0.4);'/>"
        )
    else:
        bloco_img = (
            f"<div style='width:{tamanho}px;height:{tamanho}px;border-radius:12px;"
            "background:rgba(138,5,190,0.22);display:flex;align-items:center;"
            "justify-content:center;font-size:22px;flex-shrink:0;"
            "border:1px solid rgba(168,85,247,0.35);'>🏷️</div>"
        )

    sub_html = (
        f"<div style='font-size:0.86rem;color:#DDD6FE;margin-top:4px;'>{extra_badge_html}{sub_seg}{badge_html}</div>"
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
            rotulo = "🔗 Ver no Google" if "google.com" in of.get("url", "") else "🔗 Ir para a Loja"
            st.link_button(rotulo, of["url"], use_container_width=True)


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


# --- SIDEBAR (oculta por padrão no celular) ---
with st.sidebar:
    st.subheader("⚡ Ações Rápidas")
    if st.button("🔄 Atualizar Todos os Preços", use_container_width=True):
        produtos = listar_produtos()
        if not produtos:
            st.info("Nenhum produto cadastrado.")
        else:
            atualizados = 0
            falhas = 0
            progresso = st.progress(0)
            for idx, prod in enumerate(produtos):
                res = checar_e_atualizar_media_seguro(
                    prod["url"],
                    nome_produto=prod["nome"],
                    imagem_referencia_url=prod.get("imagem_url", ""),
                )
                if res.get("imagem_url") and not prod.get("imagem_url"):
                    atualizar_imagem_seguro(prod["id"], res["imagem_url"])
                for hw in res.get("historico_web", []):
                    registrar_preco_seguro(
                        prod["id"],
                        hw["preco"],
                        fonte=hw["fonte"],
                        url_oferta=hw["url"],
                        coletado_em=hw["data"],
                    )
                if res["sucesso"]:
                    registrar_preco_seguro(
                        prod["id"],
                        res["preco"],
                        fonte=prod.get("loja") or res["loja"],
                        url_oferta=prod["url"],
                    )
                    atualizados += 1
                else:
                    falhas += 1
                progresso.progress((idx + 1) / len(produtos))
            st.toast(f"Atualizados: {atualizados} | Sem leitura: {falhas}")
            st.rerun()

    if st.button("🧪 Carregar Dados de Exemplo", use_container_width=True):
        if carregar_dados_exemplo():
            st.toast("Exemplos carregados!")
            st.rerun()
        else:
            st.info("Já existem produtos cadastrados no banco.")


# --- CONTEÚDO PRINCIPAL MOBILE-FIRST ---
st.title("🏷️ Rastreador de Preços")

if not obter_chave_segura("SERPER_API_KEY") or not obter_chave_segura("GEMINI_API_KEY"):
    st.info(
        "🔐 Configure **SERPER_API_KEY** e **GEMINI_API_KEY** em "
        "**Settings > Secrets** no Streamlit Cloud (ou no `.env` local)."
    )

aba_atual = st.radio(
    "Navegação",
    ["🔍 Buscar", "📊 Monitorados"],
    horizontal=True,
    label_visibility="collapsed",
)

if aba_atual != st.session_state.get("aba_anterior"):
    st.session_state["aba_anterior"] = aba_atual
    if aba_atual == "📊 Monitorados":
        st.session_state["precisa_atualizar_monitorados"] = True

if aba_atual == "🔍 Buscar":
    termo_busca = st.text_input(
        "O que você procura?",
        placeholder="Ex: kit meias cano curto, Demaquilante Bioré...",
        label_visibility="collapsed",
    )
    pesquisar = st.button("🔍 Buscar Ao Vivo", use_container_width=True)

    # Histórico rápido de buscas recentes (1 toque no celular)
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

    # Câmera traseira / galeria (sem câmera frontal do navegador)
    with st.expander("📷 Buscar pela Câmera Traseira / Foto", expanded=False):
        st.caption("No celular, toque em **Browse files** e escolha **Câmera** para fotografar com a câmera traseira.")
        foto_escolhida = st.file_uploader(
            "Tirar foto (Câmera Traseira) ou escolher da galeria",
            type=["jpg", "jpeg", "png", "webp"],
        )

        if foto_escolhida is not None:
            if st.button("📸 Identificar e Buscar Produto", use_container_width=True):
                img_bytes = foto_escolhida.getvalue()
                gemini_key = obter_chave_segura("GEMINI_API_KEY")

                with st.spinner("Identificando produto pela foto com IA..."):
                    id_res = reconhecer_foto_seguro(img_bytes, gemini_key)

                if id_res["sucesso"]:
                    termo_foto = id_res["nome"]
                    registrar_busca_recente(termo_foto)
                    st.toast(f"Identificado: {termo_foto}")
                    with st.spinner(f"Buscando '{termo_foto}'..."):
                        res_busca = executar_busca_ao_vivo(termo_foto, imagem_referencia_bytes=img_bytes)
                    res_busca["termo_identificado"] = termo_foto
                    st.session_state["ultima_busca"] = res_busca
                    st.session_state["busca_aberta_idx"] = None
                    st.rerun()
                else:
                    st.warning(id_res["erro"])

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
            aviso_ord = "Melhores avaliações e mais vendidos" if eh_gen else "Menor preço"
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
                        st.caption(
                            f"Média: {formatar_brl(grupo['media_ofertas'])} · "
                            f"{qtd_on} online · {qtd_fis} Irati - PR"
                        )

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
                                registrar_preco_seguro(
                                    pid,
                                    of["preco"],
                                    fonte=of["loja"],
                                    url_oferta=of["url"],
                                    coletado_em=agora_lote,
                                )
                            if buscar_historico_web:
                                serper_key = obter_chave_segura("SERPER_API_KEY")
                                for hw in buscar_historico_web(grupo["nome"], serper_api_key=serper_key):
                                    registrar_preco_seguro(
                                        pid,
                                        hw["preco"],
                                        fonte=hw["fonte"],
                                        url_oferta=hw["url"],
                                        coletado_em=hw["data"],
                                    )
                            st.toast(f"'{grupo['nome'][:30]}' salvo em Monitorados!")
                            st.rerun()

                        render_lista_ofertas_expansiveis(grupo["ofertas"])


elif aba_atual == "📊 Monitorados":
    if st.session_state.pop("precisa_atualizar_monitorados", False):
        prods_auto = listar_produtos()
        if prods_auto:
            with st.spinner("Atualizando preços e médias automaticamente..."):
                for prod in prods_auto:
                    res = checar_e_atualizar_media_seguro(
                        prod["url"],
                        nome_produto=prod["nome"],
                        imagem_referencia_url=prod.get("imagem_url", ""),
                    )
                    if res.get("imagem_url") and not prod.get("imagem_url"):
                        atualizar_imagem_seguro(prod["id"], res["imagem_url"])
                    for hw in res.get("historico_web", []):
                        registrar_preco_seguro(
                            prod["id"],
                            hw["preco"],
                            fonte=hw["fonte"],
                            url_oferta=hw["url"],
                            coletado_em=hw["data"],
                        )
                    ofertas_enc = res.get("ofertas_encontradas", [])
                    if ofertas_enc:
                        st.session_state[f"ofertas_ao_vivo_{prod['id']}"] = ofertas_enc
                        agora_lote = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        for of in reversed(sorted(ofertas_enc[:5], key=lambda x: x["preco"])):
                            registrar_preco_seguro(
                                prod["id"],
                                of["preco"],
                                fonte=of["loja"],
                                url_oferta=of["url"],
                                coletado_em=agora_lote,
                            )
                    elif res["sucesso"]:
                        registrar_preco_seguro(
                            prod["id"],
                            res["preco"],
                            fonte=prod.get("loja") or res["loja"],
                            url_oferta=prod["url"],
                        )
            st.toast("Preços e médias atualizados!")
    # Cadastro rápido por URL direto na tela (sem precisar abrir menu lateral no celular)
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
                        res_url = checar_e_atualizar_media_seguro(
                            url_input,
                            nome_produto=nome_input,
                            imagem_referencia_url=img_input.strip(),
                        )
                    img_final = img_input.strip() or res_url.get("imagem_url", "")
                    pid = salvar_produto_seguro(
                        nome=nome_input,
                        url=url_input,
                        loja=loja_input,
                        preco_alvo=alvo,
                        imagem_url=img_final,
                    )
                    for hw in res_url.get("historico_web", []):
                        registrar_preco_seguro(
                            pid,
                            hw["preco"],
                            fonte=hw["fonte"],
                            url_oferta=hw["url"],
                            coletado_em=hw["data"],
                        )
                    if res_url["sucesso"]:
                        registrar_preco_seguro(
                            pid,
                            res_url["preco"],
                            fonte=loja_input.strip() or res_url["loja"],
                            url_oferta=url_input,
                        )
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
                            res = checar_e_atualizar_media_seguro(
                                p["url"],
                                nome_produto=p["nome"],
                                imagem_referencia_url=img_final,
                            )
                        if res.get("imagem_url") and not img_final:
                            atualizar_imagem_seguro(p["id"], res["imagem_url"])

                        for hw in res.get("historico_web", []):
                            registrar_preco_seguro(
                                p["id"],
                                hw["preco"],
                                fonte=hw["fonte"],
                                url_oferta=hw["url"],
                                coletado_em=hw["data"],
                            )

                        ofertas_enc = res.get("ofertas_encontradas", [])
                        if ofertas_enc:
                            st.session_state[f"ofertas_ao_vivo_{p['id']}"] = ofertas_enc
                            agora_lote = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            for of in reversed(sorted(ofertas_enc[:5], key=lambda x: x["preco"])):
                                registrar_preco_seguro(
                                    p["id"],
                                    of["preco"],
                                    fonte=of["loja"],
                                    url_oferta=of["url"],
                                    coletado_em=agora_lote,
                                )
                            st.toast(f"Atualizado! {len(ofertas_enc)} loja(s) encontrada(s).")
                            st.rerun()
                        elif res["sucesso"]:
                            registrar_preco_seguro(
                                p["id"],
                                res["preco"],
                                fonte=res["loja"] or p.get("loja") or "Ao Vivo",
                                url_oferta=p["url"],
                            )
                            st.toast(f"Novo preço: {formatar_brl(res['preco'])}")
                            st.rerun()
                        else:
                            st.warning(res["erro"])

                    if stats["total_registros"] > 0:
                        render_metricas_2x2(stats)
                        st.caption(
                            f"Base: {stats['total_registros']} coleta(s) · "
                            f"Última: {formatar_data_curta(stats['ultima_atualizacao'])}"
                        )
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
