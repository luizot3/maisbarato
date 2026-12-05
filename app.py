import html
import inspect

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

st.set_page_config(
    page_title="Rastreador de Preços",
    page_icon="🏷️",
    layout="wide",
)

init_db()

# Chave padrão embutida para uso pessoal no Google Shopping e Marketplaces (Serper.dev)
DEFAULT_SERPER_API_KEY = "755df44dd8a6ae6ecd2a345b53c9ac77cd9915c6"


def formatar_brl(valor: float) -> str:
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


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
) -> int:
    sig = inspect.signature(registrar_preco)
    kwargs = {"fonte": fonte}
    if "url_oferta" in sig.parameters:
        kwargs["url_oferta"] = url_oferta
    return registrar_preco(produto_id, preco, **kwargs)


def atualizar_imagem_seguro(produto_id: int, imagem_url: str) -> None:
    fn = getattr(database, "atualizar_imagem_produto", None)
    if fn and imagem_url:
        fn(produto_id, imagem_url)


def checar_preco_seguro(url: str, nome_produto: str = "") -> dict:
    serper_key = obter_secret("SERPER_API_KEY", DEFAULT_SERPER_API_KEY)
    sig = inspect.signature(buscar_preco_url)
    if "nome_produto" in sig.parameters:
        return buscar_preco_url(url, nome_produto=nome_produto, serper_api_key=serper_key)
    res = buscar_preco_url(url)
    if not res["sucesso"] and nome_produto:
        busca = executar_busca_ao_vivo(nome_produto)
        if busca["sucesso"] and busca["resultados"]:
            melhor = busca["resultados"][0]
            return {
                "sucesso": True,
                "preco": melhor["preco"],
                "titulo": nome_produto,
                "loja": melhor["loja"],
                "imagem_url": melhor.get("imagem_url", ""),
                "erro": None,
            }
    return res


def executar_busca_ao_vivo(termo: str) -> dict:
    serper_key = obter_secret("SERPER_API_KEY", DEFAULT_SERPER_API_KEY)
    serpapi_key = obter_secret("SERPAPI_KEY")

    sig = inspect.signature(buscar_precos_web)
    if "serper_api_key" in sig.parameters:
        res = buscar_precos_web(
            termo,
            serper_api_key=serper_key,
            serpapi_key=serpapi_key,
        )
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


def render_cabecalho_produto(nome: str, subtitulo: str = "", imagem_url: str = "", tamanho: int = 54) -> None:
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

    sub_html = f"<div style='font-size:0.84rem;opacity:0.78;margin-top:2px;'>{sub_seg}</div>" if sub_seg else ""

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
                    with st.spinner("Consultando preço e foto ao vivo..."):
                        res_url = checar_preco_seguro(url_input, nome_produto=nome_input)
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
                res = checar_preco_seguro(prod["url"], nome_produto=prod["nome"])
                if res.get("imagem_url") and not prod.get("imagem_url"):
                    atualizar_imagem_seguro(prod["id"], res["imagem_url"])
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
            img_cache = st.session_state.get("imagens_cache", {}).get(p["nome"], "")
            img_final = p.get("imagem_url") or img_cache
            aberto = st.session_state["produto_aberto_id"] == p["id"]

            with st.container(border=True):
                preco_resumo = formatar_brl(atual) if atual is not None else "Sem preço"
                render_cabecalho_produto(p["nome"], preco_resumo, img_final, tamanho=52)

                label_btn = "🔼 Recolher detalhes" if aberto else "🔽 Ver detalhes"
                if st.button(label_btn, key=f"toggle_{p['id']}", use_container_width=True):
                    st.session_state["produto_aberto_id"] = None if aberto else p["id"]
                    st.rerun()

                if aberto:
                    stats = calcular_estatisticas(p["id"])

                    c1, c2, c3 = st.columns([2, 2, 1])
                    with c1:
                        if st.button("🌐 Checar Ao Vivo", key=f"chk_{p['id']}", use_container_width=True):
                            with st.spinner("Consultando URL e marketplaces..."):
                                res = checar_preco_seguro(p["url"], nome_produto=p["nome"])
                            if res.get("imagem_url") and not img_final:
                                atualizar_imagem_seguro(p["id"], res["imagem_url"])
                            if res["sucesso"]:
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

                    with c2:
                        if st.button("🔄 Atualizar Média na Web", key=f"med_{p['id']}", use_container_width=True):
                            with st.spinner("Buscando ofertas atuais para atualizar a média..."):
                                busca = executar_busca_ao_vivo(p["nome"])
                            if busca["sucesso"] and busca["resultados"]:
                                for of in busca["resultados"][:5]:
                                    registrar_preco_seguro(
                                        p["id"],
                                        of["preco"],
                                        fonte=of["loja"],
                                        url_oferta=of["url"],
                                    )
                                st.toast("Média histórica atualizada com ofertas atuais!")
                                st.rerun()
                            else:
                                st.warning("Nenhuma nova oferta encontrada para atualizar a média.")

                    with c3:
                        if st.button("🗑️ Remover", key=f"del_{p['id']}", use_container_width=True):
                            remover_produto(p["id"])
                            st.session_state["produto_aberto_id"] = None
                            st.toast("Produto removido.")
                            st.rerun()

                    if stats["total_registros"] > 0:
                        m1, m2, m3, m4 = st.columns(4)
                        delta_str = f"{stats['variacao_media_pct']:+.1f}% vs média"
                        m1.metric(
                            "Preço Atual",
                            formatar_brl(stats["preco_atual"]),
                            delta=delta_str,
                            delta_color="inverse",
                        )
                        m2.metric("Média Histórica", formatar_brl(stats["media_historica"]))
                        m3.metric("Menor Preço", formatar_brl(stats["preco_minimo"]))
                        m4.metric("Maior Preço", formatar_brl(stats["preco_maximo"]))
                        st.caption(
                            f"Base de cálculo: {stats['total_registros']} coleta(s) · "
                            f"Última atualização: {stats['ultima_atualizacao']}"
                        )
                    else:
                        st.info("Sem registros de preço ainda. Clique em **Checar Ao Vivo** ou **Atualizar Média na Web**.")


with tab_busca:
    st.subheader("Buscar e Comparar Preços por Produto")
    st.caption("Consulta Google Shopping, Shopee, Mercado Livre, Amazon, Magalu, KaBuM, Buscapé e Zoom, agrupando por produto.")

    col_q, col_btn = st.columns([4, 1])
    with col_q:
        termo_busca = st.text_input(
            "O que você quer pesquisar?",
            placeholder="Ex: LG Soundbar S40T, Sabonete Dove 90g...",
            label_visibility="collapsed",
        )
    with col_btn:
        pesquisar = st.button("🔍 Buscar Ao Vivo", use_container_width=True)

    if pesquisar and termo_busca.strip():
        with st.spinner("Buscando e agrupando ofertas nos marketplaces..."):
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

                with st.container(border=True):
                    subtitulo_grp = (
                        f"A partir de {formatar_brl(grupo['menor_preco'])} · "
                        f"Média: {formatar_brl(grupo['media_ofertas'])} · "
                        f"{qtd_ofertas} oferta(s)"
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
                        for of in grupo["ofertas"]:
                            registrar_preco_seguro(
                                pid,
                                of["preco"],
                                fonte=of["loja"],
                                url_oferta=of["url"],
                            )
                        st.toast(f"'{grupo['nome'][:35]}' salvo em Produtos Monitorados!")
                        st.rerun()

                    with st.expander(f"Ver {qtd_ofertas} oferta(s) de {grupo['nome'][:40]}..."):
                        for of in grupo["ofertas"]:
                            with st.container(border=True):
                                st.markdown(
                                    f"**{of['loja']}** · {formatar_brl(of['preco'])}  \n"
                                    f"<span style='font-size:0.84rem;opacity:0.8;'>Fonte: {of['fonte']}</span>",
                                    unsafe_allow_html=True,
                                )
                                st.link_button("Abrir Oferta", of["url"], use_container_width=True)
