import html
import inspect
from datetime import datetime

import requests
import streamlit as st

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

st.set_page_config(
    page_title="Rastreador de Preços",
    page_icon="🏷️",
    layout="wide",
)

init_db()

DEFAULT_SERPER_API_KEY = "755df44dd8a6ae6ecd2a345b53c9ac77cd9915c6"

st.markdown(
    """
    <style>
    .grid-2x2 {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 8px;
        margin: 8px 0 6px 0;
    }
    .metric-card {
        background: rgba(128, 128, 128, 0.10);
        border: 1px solid rgba(128, 128, 128, 0.22);
        border-radius: 10px;
        padding: 10px 12px;
    }
    .metric-label {
        font-size: 0.78rem;
        opacity: 0.78;
        margin-bottom: 2px;
    }
    .metric-val {
        font-size: 1.15rem;
        font-weight: 700;
        line-height: 1.2;
    }
    .metric-sub {
        font-size: 0.74rem;
        opacity: 0.72;
        margin-top: 4px;
    }
    .badge-oportunidade {
        display: inline-block;
        font-size: 0.74rem;
        font-weight: 600;
        padding: 2px 8px;
        border-radius: 999px;
        margin-left: 6px;
        vertical-align: middle;
    }
    .badge-bom {
        background: rgba(46, 204, 113, 0.18);
        color: #2ecc71;
        border: 1px solid rgba(46, 204, 113, 0.4);
    }
    .badge-caro {
        background: rgba(231, 76, 60, 0.18);
        color: #ff6b6b;
        border: 1px solid rgba(231, 76, 60, 0.4);
    }
    .badge-neutro {
        background: rgba(149, 165, 166, 0.18);
        color: #b2bec3;
        border: 1px solid rgba(149, 165, 166, 0.35);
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


def obter_secret(nome: str, padrao: str = "") -> str:
    try:
        return st.secrets.get(nome, padrao) or padrao
    except Exception:
        return padrao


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
    serper_key = obter_secret("SERPER_API_KEY", DEFAULT_SERPER_API_KEY)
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
    if buscar_historico_web and nome_produto:
        hist_web = buscar_historico_web(nome_produto, serper_api_key=serper_key)
    res["historico_web"] = hist_web
    return res


def executar_busca_ao_vivo(termo: str, imagem_referencia_url: str = "") -> dict:
    serper_key = obter_secret("SERPER_API_KEY", DEFAULT_SERPER_API_KEY)
    serpapi_key = obter_secret("SERPAPI_KEY")

    sig = inspect.signature(buscar_precos_web)
    if "serper_api_key" in sig.parameters:
        kwargs = {
            "serper_api_key": serper_key,
            "serpapi_key": serpapi_key,
        }
        if "imagem_referencia_url" in sig.parameters and imagem_referencia_url:
            kwargs["imagem_referencia_url"] = imagem_referencia_url
        res = buscar_precos_web(termo, **kwargs)
        if "grupos" in res:
            return res

    try:
        resp = requests.post(
            "https://google.serper.dev/shopping",
            json={"q": termo.strip(), "gl": "br", "hl": "pt-br", "num": 20},
            headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
            timeout=12,
        )
        resp.raise_for_status()
        data = resp.json()
        resultados = []
        for item in data.get("shopping", [])[:20]:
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
                        "fonte": "Google Shopping",
                    }
                )
        resultados.sort(key=lambda x: x["preco"])
        if not resultados:
            return {"sucesso": False, "resultados": [], "grupos": [], "fontes_ativas": [], "erro": "Nenhuma oferta encontrada."}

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
            grupos.append(
                {
                    "nome": g["nome"],
                    "imagem_url": g["imagem_url"],
                    "menor_preco": min(precos),
                    "maior_preco": max(precos),
                    "media_ofertas": round(sum(precos) / len(precos), 2),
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
            "erro": None,
        }
    except requests.RequestException as exc:
        return {"sucesso": False, "resultados": [], "grupos": [], "fontes_ativas": [], "erro": f"Erro ao consultar: {exc}"}


def calcular_badge_html(atual, media) -> str:
    if atual is None or media is None or media <= 0:
        return ""
    diff_pct = ((atual - media) / media) * 100
    if diff_pct <= -3.0:
        return f"<span class='badge-oportunidade badge-bom'>{diff_pct:+.1f}% vs média</span>"
    if diff_pct >= 5.0:
        return f"<span class='badge-oportunidade badge-caro'>{diff_pct:+.1f}% vs média</span>"
    return "<span class='badge-oportunidade badge-neutro'>Na média</span>"


def render_cabecalho_produto(
    nome: str,
    subtitulo: str = "",
    imagem_url: str = "",
    tamanho: int = 54,
    badge_html: str = "",
) -> None:
    nome_seg = html.escape(nome)
    sub_seg = html.escape(subtitulo) if subtitulo else ""

    if imagem_url and str(imagem_url).startswith(("http://", "https://")):
        img_seg = html.escape(imagem_url, quote=True)
        bloco_img = (
            f"<img src='{img_seg}' alt='{nome_seg}' "
            f"style='width:{tamanho}px;height:{tamanho}px;object-fit:contain;"
            "border-radius:8px;background:#ffffff;padding:2px;flex-shrink:0;"
            "border:1px solid rgba(128,128,128,0.25);'/>"
        )
    else:
        bloco_img = (
            f"<div style='width:{tamanho}px;height:{tamanho}px;border-radius:8px;"
            "background:rgba(128,128,128,0.15);display:flex;align-items:center;"
            "justify-content:center;font-size:22px;flex-shrink:0;'>🏷️</div>"
        )

    sub_html = (
        f"<div style='font-size:0.86rem;opacity:0.85;margin-top:3px;'>{sub_seg}{badge_html}</div>"
        if (sub_seg or badge_html)
        else ""
    )

    st.markdown(
        f"""
        <div style="display:flex;align-items:center;gap:12px;margin-bottom:6px;">
            {bloco_img}
            <div style="min-width:0;">
                <div style="font-weight:700;font-size:1.02rem;line-height:1.25;">{nome_seg}</div>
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
    for of in ofertas:
        with st.container(border=True):
            c_txt, c_btn = st.columns([3, 2])
            with c_txt:
                st.markdown(f"**{of['loja']}** · **{formatar_brl(of['preco'])}**")
                st.caption(f"Fonte: {of.get('fonte', of['loja'])}")
            with c_btn:
                rotulo = "🔗 Ver no Google" if "google.com" in of.get("url", "") else "🔗 Ir para a Loja"
                st.link_button(rotulo, of["url"], use_container_width=True)


def render_lista_ofertas_separadas(ofertas: list) -> None:
    if not ofertas:
        return
    online = [o for o in ofertas if o.get("tipo_loja", "online") == "online"]
    fisicas = [o for o in ofertas if o.get("tipo_loja") == "fisica"]

    if online and fisicas:
        t_on, t_fis = st.tabs([f"🛒 Lojas Online ({len(online)})", f"🏬 Lojas Físicas ({len(fisicas)})"])
        with t_on:
            _render_cards_ofertas(online)
        with t_fis:
            _render_cards_ofertas(fisicas)
    elif online:
        st.markdown(f"**🛒 Lojas Online ({len(online)}):**")
        _render_cards_ofertas(online)
    else:
        st.markdown(f"**🏬 Lojas Físicas ({len(fisicas)}):**")
        _render_cards_ofertas(fisicas)


# --- SIDEBAR: Cadastro e ações rápidas ---
with st.sidebar:
    st.header("➕ Novo Produto")
    with st.form("form_novo_produto", clear_on_submit=True):
        nome_input = st.text_input("Nome do produto", placeholder="Ex: SSD NVMe 1TB")
        url_input = st.text_input("URL da loja", placeholder="https://...")
        loja_input = st.text_input("Loja (opcional)", placeholder="Ex: Amazon, Kabum")
        img_input = st.text_input("URL da foto (opcional)", placeholder="https://...")
        alvo_input = st.number_input(
            "Preço-alvo desejado (R$, opcional)",
            min_value=0.0,
            step=10.0,
            value=0.0,
        )
        checar_agora = st.checkbox("Checar preço ao vivo ao salvar", value=True)
        submitted = st.form_submit_button("Salvar Produto", use_container_width=True)

        if submitted:
            if not nome_input.strip() or not url_input.strip():
                st.error("Preencha pelo menos o nome e a URL do produto.")
            else:
                alvo = alvo_input if alvo_input > 0 else None
                res_url = None
                img_final = img_input.strip()

                if checar_agora:
                    with st.spinner("Consultando preço, foto e histórico na web..."):
                        res_url = checar_e_atualizar_media_seguro(
                            url_input,
                            nome_produto=nome_input,
                            imagem_referencia_url=img_final,
                        )
                    if not img_final and res_url.get("imagem_url"):
                        img_final = res_url["imagem_url"]

                pid = salvar_produto_seguro(
                    nome=nome_input,
                    url=url_input,
                    loja=loja_input,
                    preco_alvo=alvo,
                    imagem_url=img_final,
                )

                if checar_agora and res_url:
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
                        st.toast("Produto salvo! Não foi possível ler o preço agora.")
                else:
                    st.toast("Produto adicionado ao monitoramento!")
                st.rerun()

    st.divider()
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


# --- CONTEÚDO PRINCIPAL ---
st.title("🏷️ Rastreador e Comparador de Preços")

tab_painel, tab_busca = st.tabs(["📊 Produtos Monitorados", "🔍 Busca ao Vivo"])

with tab_painel:
    produtos = listar_produtos()

    if not produtos:
        st.info(
            "Nenhum produto monitorado ainda. Busque na aba **Busca ao Vivo**, cadastre na barra lateral "
            "ou clique em **Carregar Dados de Exemplo**."
        )
    else:
        st.subheader("Seus Produtos Monitorados")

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
                render_cabecalho_produto(p["nome"], preco_resumo, img_final, tamanho=52, badge_html=badge_card)

                label_btn = "🔼 Recolher" if aberto else "🔽 Ver detalhes"
                if st.button(label_btn, key=f"toggle_{p['id']}", use_container_width=True):
                    st.session_state["produto_aberto_id"] = None if aberto else p["id"]
                    st.rerun()

                if aberto:
                    stats = calcular_estatisticas(p["id"])

                    if st.button("🔄 Checar Ao Vivo e Atualizar Média", key=f"chk_{p['id']}", use_container_width=True):
                        with st.spinner("Consultando lojas ao vivo e histórico na web..."):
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
                            for of in ofertas_enc[:5]:
                                registrar_preco_seguro(
                                    p["id"],
                                    of["preco"],
                                    fonte=of["loja"],
                                    url_oferta=of["url"],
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

                    if st.button("🗑️ Excluir Produto", key=f"del_{p['id']}", use_container_width=True):
                        remover_produto(p["id"])
                        st.session_state["produto_aberto_id"] = None
                        st.toast("Produto removido.")
                        st.rerun()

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
                        render_lista_ofertas_separadas(ofertas_salvas)


with tab_busca:
    st.subheader("Buscar e Comparar Preços por Produto")
    st.caption("Resultados filtrados automaticamente pelo nome e imagem, separados entre lojas online e lojas físicas.")

    col_q, col_btn = st.columns([4, 1])
    with col_q:
        termo_busca = st.text_input(
            "O que você quer pesquisar?",
            placeholder="Ex: Demaquilante Bioré, Fogão Mueller 5 Bocas Decorato...",
            label_visibility="collapsed",
        )
    with col_btn:
        pesquisar = st.button("🔍 Buscar Ao Vivo", use_container_width=True)

    if pesquisar and termo_busca.strip():
        with st.spinner("Buscando e validando ofertas nos marketplaces..."):
            res_busca = executar_busca_ao_vivo(termo_busca)
        st.session_state["ultima_busca"] = res_busca

    res_salvo = st.session_state.get("ultima_busca")
    if res_salvo:
        if not res_salvo["sucesso"]:
            st.warning(res_salvo["erro"])
        else:
            grupos = res_salvo.get("grupos", [])
            fontes_str = ", ".join(res_salvo.get("fontes_ativas", []))
            st.success(
                f"{len(grupos)} produto(s) agrupado(s) ({len(res_salvo['resultados'])} ofertas) · "
                f"Fontes: {fontes_str}"
            )

            for idx, grupo in enumerate(grupos):
                melhor_oferta = grupo["ofertas"][0]
                qtd_ofertas = len(grupo["ofertas"])
                qtd_on = len(grupo.get("ofertas_online", []))
                qtd_fis = len(grupo.get("ofertas_fisicas", []))

                with st.container(border=True):
                    subtitulo_grp = (
                        f"A partir de {formatar_brl(grupo['menor_preco'])} · "
                        f"Média: {formatar_brl(grupo['media_ofertas'])} · "
                        f"{qtd_on} online / {qtd_fis} física(s)"
                    )
                    render_cabecalho_produto(
                        grupo["nome"],
                        subtitulo_grp,
                        grupo.get("imagem_url", ""),
                        tamanho=58,
                    )

                    if st.button("➕ Monitorar Produto e Ofertas", key=f"mon_grp_{idx}", use_container_width=True):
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
                        for of in grupo["ofertas"]:
                            registrar_preco_seguro(
                                pid,
                                of["preco"],
                                fonte=of["loja"],
                                url_oferta=of["url"],
                            )
                        if buscar_historico_web:
                            serper_key = obter_secret("SERPER_API_KEY", DEFAULT_SERPER_API_KEY)
                            for hw in buscar_historico_web(grupo["nome"], serper_api_key=serper_key):
                                registrar_preco_seguro(
                                    pid,
                                    hw["preco"],
                                    fonte=hw["fonte"],
                                    url_oferta=hw["url"],
                                    coletado_em=hw["data"],
                                )
                        st.toast(f"'{grupo['nome'][:35]}' salvo em Produtos Monitorados!")
                        st.rerun()

                    with st.expander(f"Ver {qtd_ofertas} oferta(s) de {grupo['nome'][:40]}..."):
                        render_lista_ofertas_separadas(grupo["ofertas"])
