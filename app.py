import inspect

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

from database import (
    adicionar_produto,
    calcular_estatisticas,
    carregar_dados_exemplo,
    init_db,
    listar_produtos,
    obter_historico,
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

# Chave padrão embutida para uso pessoal no Google Shopping (Serper.dev)
DEFAULT_SERPER_API_KEY = "755df44dd8a6ae6ecd2a345b53c9ac77cd9915c6"


def formatar_brl(valor: float) -> str:
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def obter_secret(nome: str, padrao: str = "") -> str:
    try:
        return st.secrets.get(nome, padrao) or padrao
    except Exception:
        return padrao


def executar_busca_ao_vivo(termo: str) -> dict:
    """Executa a busca usando scraper.py atualizado ou fallback direto via Serper.dev."""
    serper_key = obter_secret("SERPER_API_KEY", DEFAULT_SERPER_API_KEY)
    serpapi_key = obter_secret("SERPAPI_KEY")

    sig = inspect.signature(buscar_precos_web)
    if "serper_api_key" in sig.parameters:
        return buscar_precos_web(
            termo,
            serper_api_key=serper_key,
            serpapi_key=serpapi_key,
        )

    # Fallback caso scraper.py no servidor ainda esteja na versão antiga
    try:
        resp = requests.post(
            "https://google.serper.dev/shopping",
            json={"q": termo.strip(), "gl": "br", "hl": "pt-br", "num": 8},
            headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
            timeout=12,
        )
        resp.raise_for_status()
        data = resp.json()
        resultados = []
        for item in data.get("shopping", [])[:8]:
            preco_val = limpar_preco(str(item.get("price", "")))
            link = item.get("link") or ""
            if preco_val and link:
                resultados.append(
                    {
                        "titulo": str(item.get("title", termo))[:90],
                        "preco": preco_val,
                        "loja": item.get("source") or "Google Shopping",
                        "url": link,
                        "fonte": "Google Shopping (Serper)",
                    }
                )
        resultados.sort(key=lambda x: x["preco"])
        if not resultados:
            return {"sucesso": False, "resultados": [], "erro": "Nenhuma oferta encontrada para esse termo."}
        return {"sucesso": True, "resultados": resultados, "erro": None}
    except requests.RequestException as exc:
        return {"sucesso": False, "resultados": [], "erro": f"Erro ao consultar Google Shopping: {exc}"}


# --- SIDEBAR: Cadastro e ações rápidas ---
with st.sidebar:
    st.header("➕ Novo Produto")
    with st.form("form_novo_produto", clear_on_submit=True):
        nome_input = st.text_input("Nome do produto", placeholder="Ex: SSD NVMe 1TB")
        url_input = st.text_input("URL da loja", placeholder="https://...")
        loja_input = st.text_input("Loja (opcional)", placeholder="Ex: Amazon, Kabum")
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
                pid = adicionar_produto(nome_input, url_input, loja_input, alvo)
                if checar_agora:
                    with st.spinner("Consultando preço ao vivo..."):
                        res = buscar_preco_url(url_input)
                    if res["sucesso"]:
                        registrar_preco(pid, res["preco"], fonte=f"URL ({res['loja']})")
                        st.success(f"Salvo! Preço encontrado: {formatar_brl(res['preco'])}")
                    else:
                        st.warning(f"Produto salvo, mas não foi possível ler o preço agora: {res['erro']}")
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
                if res["sucesso"]:
                    registrar_preco(prod["id"], res["preco"], fonte=f"URL ({res['loja']})")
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
st.caption("Monitoramento pessoal com checagem ao vivo, histórico completo e média histórica em SQLite.")

tab_painel, tab_busca = st.tabs(["📊 Painel & Histórico", "🔍 Busca ao Vivo (Google Shopping / Web)"])

with tab_painel:
    produtos = listar_produtos()

    if not produtos:
        st.info(
            "Nenhum produto monitorado ainda. Cadastre um na barra lateral ou clique em "
            "**Carregar Dados de Exemplo** para visualizar o dashboard."
        )
    else:
        resumo_rows = []
        for p in produtos:
            atual = p["ultimo_preco"]
            media = p["media_historica"]
            status = "Sem dados"
            if atual is not None and media is not None:
                if p["preco_alvo"] and atual <= p["preco_alvo"]:
                    status = "🎯 Atingiu preço-alvo!"
                elif atual < media:
                    status = "📉 Abaixo da média"
                elif atual > media:
                    status = "📈 Acima da média"
                else:
                    status = "➖ Na média"

            resumo_rows.append(
                {
                    "ID": p["id"],
                    "Produto": p["nome"],
                    "Loja": p["loja"] or "-",
                    "Preço Atual": formatar_brl(atual) if atual is not None else "-",
                    "Média Histórica": formatar_brl(media) if media is not None else "-",
                    "Preço-Alvo": formatar_brl(p["preco_alvo"]) if p["preco_alvo"] else "-",
                    "Status": status,
                }
            )

        st.subheader("Resumo dos Produtos Monitorados")
        st.dataframe(pd.DataFrame(resumo_rows), use_container_width=True, hide_index=True)

        st.divider()

        opcoes = {f"{p['nome']} (#{p['id']})": p for p in produtos}
        escolha = st.selectbox("Selecione um produto para ver o histórico detalhado:", list(opcoes.keys()))
        prod_sel = opcoes[escolha]
        stats = calcular_estatisticas(prod_sel["id"])

        col_btn1, col_btn2, col_btn3 = st.columns([2, 2, 1])
        with col_btn1:
            if st.button("🌐 Checar Preço Ao Vivo Agora", key="btn_check_one", use_container_width=True):
                with st.spinner("Consultando URL do produto..."):
                    res = buscar_preco_url(prod_sel["url"])
                if res["sucesso"]:
                    registrar_preco(prod_sel["id"], res["preco"], fonte=f"URL ({res['loja']})")
                    st.success(f"Novo preço registrado: {formatar_brl(res['preco'])}")
                    st.rerun()
                else:
                    st.warning(res["erro"])

        with col_btn2:
            with st.popover("✍️ Registrar Preço Manualmente", use_container_width=True):
                preco_manual = st.number_input("Valor observado (R$)", min_value=0.01, step=1.0, value=100.0)
                fonte_manual = st.text_input("Fonte", value="Registro Manual")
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
                height=420,
            )
            st.plotly_chart(fig, use_container_width=True)

            st.subheader("Histórico Completo de Coletas")
            df_exibir = df_hist[["coletado_em", "preco", "fonte"]].copy()
            df_exibir.columns = ["Data/Hora", "Preço (R$)", "Fonte"]
            df_exibir = df_exibir.sort_values("Data/Hora", ascending=False)
            st.dataframe(df_exibir, use_container_width=True, hide_index=True)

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
    st.subheader("Buscar e Comparar Preços na Web")
    st.write("Pesquise qualquer produto para consultar ofertas ao vivo no Google Shopping Brasil.")

    col_q, col_btn = st.columns([4, 1])
    with col_q:
        termo_busca = st.text_input(
            "O que você quer pesquisar?",
            placeholder="Ex: Kindle 11 geração, Air Fryer Philips Walita...",
            label_visibility="collapsed",
        )
    with col_btn:
        pesquisar = st.button("🔍 Buscar Ao Vivo", use_container_width=True)

    if pesquisar and termo_busca.strip():
        with st.spinner("Buscando ofertas ao vivo..."):
            res_busca = executar_busca_ao_vivo(termo_busca)
        st.session_state["ultima_busca"] = res_busca

    res_salvo = st.session_state.get("ultima_busca")
    if res_salvo:
        if not res_salvo["sucesso"]:
            st.warning(res_salvo["erro"])
        else:
            st.success(f"{len(res_salvo['resultados'])} oferta(s) encontrada(s), ordenadas do menor para o maior preço:")
            for idx, oferta in enumerate(res_salvo["resultados"]):
                with st.container(border=True):
                    c1, c2, c3 = st.columns([4, 2, 2])
                    c1.markdown(f"**{oferta['titulo']}**\n\nLoja: `{oferta['loja']}` · Fonte: {oferta['fonte']}")
                    c2.metric("Preço Encontrado", formatar_brl(oferta["preco"]))
                    with c3:
                        st.link_button("Abrir Oferta", oferta["url"], use_container_width=True)
                        if st.button("➕ Monitorar", key=f"mon_{idx}", use_container_width=True):
                            pid = adicionar_produto(
                                nome=oferta["titulo"],
                                url=oferta["url"],
                                loja=oferta["loja"],
                            )
                            registrar_preco(pid, oferta["preco"], fonte=oferta["fonte"])
                            st.success("Adicionado ao seu monitoramento!")
