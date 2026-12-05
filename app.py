import html

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from database import (
    adicionar_produto,
    atualizar_imagem_produto,
    calcular_estatisticas,
    carregar_dados_exemplo,
    init_db,
    listar_produtos,
    obter_historico,
    registrar_preco,
    remover_produto,
)
from scraper import buscar_preco_url, buscar_precos_web

st.set_page_config(
    page_title="Rastreador de Preços",
    page_icon="🏷️",
    layout="wide",
)

init_db()

# Chave padrão embutida para uso pessoal no Google Shopping (Serper.dev)
DEFAULT_SERPER_API_KEY = "755df44dd8a6ae6ecd2a345b53c9ac77cd9915c6"


def formatar_brl(valor: float) -> str:
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def obter_secret(nome: str, padrao: str = "") -> str:
    try:
        return st.secrets.get(nome, padrao) or padrao
    except Exception:
        return padrao


def render_cabecalho_produto(nome: str, subtitulo: str, imagem_url: str = "", tamanho: int = 58) -> None:
    """Renderiza foto pequena ao lado do nome do produto (funciona lado a lado também no celular)."""
    nome_seg = html.escape(nome)
    sub_seg = html.escape(subtitulo)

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
            "justify-content:center;font-size:24px;flex-shrink:0;'>🏷️</div>"
        )

    st.markdown(
        f"""
        <div style="display:flex;align-items:center;gap:12px;margin-bottom:8px;">
            {bloco_img}
            <div style="min-width:0;">
                <div style="font-weight:700;font-size:1.05rem;line-height:1.25;">{nome_seg}</div>
                <div style="font-size:0.85rem;opacity:0.8;margin-top:2px;">{sub_seg}</div>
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
                        res_url = buscar_preco_url(url_input)
                    if not img_final and res_url.get("imagem_url"):
                        img_final = res_url["imagem_url"]

                pid = adicionar_produto(
                    nome=nome_input,
                    url=url_input,
                    loja=loja_input,
                    preco_alvo=alvo,
                    imagem_url=img_final,
                )

                if checar_agora and res_url:
                    if res_url["sucesso"]:
                        registrar_preco(
                            pid,
                            res_url["preco"],
                            fonte=loja_input.strip() or res_url["loja"],
                            url_oferta=url_input,
                        )
                        st.success(f"Salvo! Preço encontrado: {formatar_brl(res_url['preco'])}")
                    else:
                        st.warning(f"Produto salvo, mas não foi possível ler o preço agora: {res_url['erro']}")
                else:
                    st.success("Produto adicionado ao monitoramento!")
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
                res = buscar_preco_url(prod["url"])
                if res.get("imagem_url") and not prod.get("imagem_url"):
                    atualizar_imagem_produto(prod["id"], res["imagem_url"])
                if res["sucesso"]:
                    registrar_preco(
                        prod["id"],
                        res["preco"],
                        fonte=prod.get("loja") or res["loja"],
                        url_oferta=prod["url"],
                    )
                    atualizados += 1
                else:
                    falhas += 1
                progresso.progress((idx + 1) / len(produtos))
            st.success(f"Concluído: {atualizados} atualizado(s), {falhas} sem leitura automática.")
            st.rerun()

    if st.button("🧪 Carregar Dados de Exemplo", use_container_width=True):
        if carregar_dados_exemplo():
            st.success("Exemplos carregados!")
            st.rerun()
        else:
            st.info("Já existem produtos cadastrados no banco.")


# --- CONTEÚDO PRINCIPAL ---
st.title("🏷️ Rastreador e Comparador de Preços")
st.caption("Monitoramento e busca agrupados por produto, com foto ao lado, histórico completo e média histórica.")

tab_painel, tab_busca = st.tabs(["📊 Produtos Monitorados", "🔍 Busca ao Vivo (Agrupada)"])

with tab_painel:
    produtos = listar_produtos()

    if not produtos:
        st.info(
            "Nenhum produto monitorado ainda. Cadastre um na barra lateral, busque na aba ao lado "
            "ou clique em **Carregar Dados de Exemplo**."
        )
    else:
        st.subheader("Seus Produtos Monitorados")

        if "produto_selecionado_id" not in st.session_state:
            st.session_state["produto_selecionado_id"] = produtos[0]["id"]

        for p in produtos:
            atual = p["ultimo_preco"]
            media = p["media_historica"]
            status = "Sem registros"
            if atual is not None and media is not None:
                if p["preco_alvo"] and atual <= p["preco_alvo"]:
                    status = "🎯 Atingiu preço-alvo!"
                elif atual < media:
                    status = "📉 Abaixo da média"
                elif atual > media:
                    status = "📈 Acima da média"
                else:
                    status = "➖ Na média"

            with st.container(border=True):
                subtitulo = (
                    f"{status} · Último: {formatar_brl(atual) if atual is not None else '-'} · "
                    f"Média: {formatar_brl(media) if media is not None else '-'} · "
                    f"{p['total_registros']} coleta(s)"
                )
                render_cabecalho_produto(p["nome"], subtitulo, p.get("imagem_url", ""), tamanho=56)
                if st.button("📈 Ver Histórico e Gráfico", key=f"sel_{p['id']}", use_container_width=True):
                    st.session_state["produto_selecionado_id"] = p["id"]

        st.divider()

        ids_disponiveis = {p["id"]: p for p in produtos}
        id_atual = st.session_state.get("produto_selecionado_id")
        if id_atual not in ids_disponiveis:
            id_atual = produtos[0]["id"]
            st.session_state["produto_selecionado_id"] = id_atual

        prod_sel = ids_disponiveis[id_atual]
        stats = calcular_estatisticas(prod_sel["id"])

        render_cabecalho_produto(
            prod_sel["nome"],
            f"URL principal: {prod_sel['url']}",
            prod_sel.get("imagem_url", ""),
            tamanho=64,
        )

        col_btn1, col_btn2, col_btn3 = st.columns([2, 2, 1])
        with col_btn1:
            if st.button("🌐 Checar Preço Ao Vivo Agora", key="btn_check_one", use_container_width=True):
                with st.spinner("Consultando URL do produto..."):
                    res = buscar_preco_url(prod_sel["url"])
                if res.get("imagem_url") and not prod_sel.get("imagem_url"):
                    atualizar_imagem_produto(prod_sel["id"], res["imagem_url"])
                if res["sucesso"]:
                    registrar_preco(
                        prod_sel["id"],
                        res["preco"],
                        fonte=prod_sel.get("loja") or res["loja"],
                        url_oferta=prod_sel["url"],
                    )
                    st.success(f"Novo preço registrado: {formatar_brl(res['preco'])}")
                    st.rerun()
                else:
                    st.warning(res["erro"])

        with col_btn2:
            with st.popover("✍️ Registrar Preço Manualmente", use_container_width=True):
                preco_manual = st.number_input("Valor observado (R$)", min_value=0.01, step=1.0, value=100.0)
                fonte_manual = st.text_input("Loja / Fonte", value="Registro Manual")
                if st.button("Salvar Registro"):
                    registrar_preco(prod_sel["id"], preco_manual, fonte=fonte_manual)
                    st.success("Preço registrado!")
                    st.rerun()

        with col_btn3:
            if st.button("🗑️ Remover", key="btn_del", use_container_width=True):
                remover_produto(prod_sel["id"])
                st.success("Produto removido.")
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

            historico = obter_historico(prod_sel["id"])
            df_hist = pd.DataFrame(historico)
            df_hist["coletado_em"] = pd.to_datetime(df_hist["coletado_em"])

            fig = go.Figure()
            fig.add_trace(
                go.Scatter(
                    x=df_hist["coletado_em"],
                    y=df_hist["preco"],
                    mode="lines+markers",
                    name="Preço Registrado",
                    text=df_hist["fonte"],
                    hovertemplate="%{x}<br>R$ %{y:.2f}<br>Loja/Fonte: %{text}<extra></extra>",
                    line=dict(color="#1f77b4", width=3),
                    marker=dict(size=8),
                )
            )
            fig.add_hline(
                y=stats["media_historica"],
                line_dash="dash",
                line_color="#ff7f0e",
                annotation_text=f"Média Histórica ({formatar_brl(stats['media_historica'])})",
                annotation_position="top left",
            )
            if prod_sel["preco_alvo"]:
                fig.add_hline(
                    y=prod_sel["preco_alvo"],
                    line_dash="dot",
                    line_color="#2ca02c",
                    annotation_text=f"Preço-Alvo ({formatar_brl(prod_sel['preco_alvo'])})",
                    annotation_position="bottom left",
                )

            fig.update_layout(
                title=f"Evolução de Preço — {prod_sel['nome']}",
                xaxis_title="Data da Coleta",
                yaxis_title="Preço (R$)",
                hovermode="x unified",
                height=400,
            )
            st.plotly_chart(fig, use_container_width=True)

            st.subheader("Histórico Completo de Coletas")
            df_exibir = df_hist[["coletado_em", "preco", "fonte", "url_oferta"]].copy()
            df_exibir.columns = ["Data/Hora", "Preço (R$)", "Loja / Fonte", "Link da Oferta"]
            df_exibir = df_exibir.sort_values("Data/Hora", ascending=False)
            st.dataframe(
                df_exibir,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Link da Oferta": st.column_config.LinkColumn("Link da Oferta", display_text="Abrir"),
                },
            )

            csv_bytes = df_exibir.to_csv(index=False).encode("utf-8")
            st.download_button(
                "⬇️ Baixar Histórico (CSV)",
                data=csv_bytes,
                file_name=f"historico_produto_{prod_sel['id']}.csv",
                mime="text/csv",
            )
        else:
            st.info("Este produto ainda não possui registros de preço. Clique em **Checar Preço Ao Vivo Agora** ou registre um valor manualmente.")


with tab_busca:
    st.subheader("Buscar e Comparar Preços por Produto")
    st.write("Consulta simultânea no Google Shopping, Buscapé, Zoom e Mercado Livre, agrupando ofertas pelo nome do produto.")

    col_q, col_btn = st.columns([4, 1])
    with col_q:
        termo_busca = st.text_input(
            "O que você quer pesquisar?",
            placeholder="Ex: LG Soundbar S40T, Kindle 11 geração...",
            label_visibility="collapsed",
        )
    with col_btn:
        pesquisar = st.button("🔍 Buscar Ao Vivo", use_container_width=True)

    if pesquisar and termo_busca.strip():
        with st.spinner("Consultando Google Shopping, Buscapé, Zoom e Mercado Livre..."):
            res_busca = buscar_precos_web(
                termo_busca,
                serper_api_key=obter_secret("SERPER_API_KEY", DEFAULT_SERPER_API_KEY),
                serpapi_key=obter_secret("SERPAPI_KEY"),
            )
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
                        f"{qtd_ofertas} oferta(s) ({', '.join(grupo['fontes'])})"
                    )
                    render_cabecalho_produto(
                        grupo["nome"],
                        subtitulo_grp,
                        grupo.get("imagem_url", ""),
                        tamanho=60,
                    )

                    if st.button("➕ Monitorar Produto e Ofertas", key=f"mon_grp_{idx}", use_container_width=True):
                        pid = adicionar_produto(
                            nome=grupo["nome"],
                            url=melhor_oferta["url"],
                            loja=melhor_oferta["loja"],
                            imagem_url=grupo.get("imagem_url", ""),
                        )
                        for of in grupo["ofertas"]:
                            registrar_preco(
                                pid,
                                of["preco"],
                                fonte=of["loja"],
                                url_oferta=of["url"],
                            )
                        st.success("Produto e todas as ofertas salvos no monitoramento!")

                    with st.expander(f"Ver todas as {qtd_ofertas} oferta(s) de {grupo['nome'][:45]}..."):
                        for of in grupo["ofertas"]:
                            with st.container(border=True):
                                st.markdown(
                                    f"**{of['loja']}** · {formatar_brl(of['preco'])}  \n"
                                    f"<span style='font-size:0.85rem;opacity:0.8;'>Fonte: {of['fonte']}</span>",
                                    unsafe_allow_html=True,
                                )
                                st.link_button("Abrir Oferta", of["url"], use_container_width=True)
