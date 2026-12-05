import json
import os
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional
from urllib.parse import quote_plus, urlparse

import requests
from bs4 import BeautifulSoup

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

TIMEOUT = 12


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


def _extrair_detalhes_compra(texto: str) -> Dict[str, str]:
    frete = ""
    pagamento = ""
    if not texto:
        return {"frete": frete, "pagamento": pagamento}

    if re.search(r"frete\s+gr[aá]tis|entrega\s+gr[aá]tis|envio\s+gr[aá]tis", texto, re.I):
        frete = "Frete grátis"
    elif re.search(r"frete\s+a\s+partir|entrega\s+em", texto, re.I):
        m_frete = re.search(r"(frete[^.;\n]{0,40}|entrega[^.;\n]{0,40})", texto, re.I)
        if m_frete:
            frete = m_frete.group(1).strip()

    m_parc = re.search(
        r"(\d{1,2}x\s*(?:de\s*R\$\s*[\d.,]+|sem\s+juros)[^.;\n]{0,25})",
        texto,
        re.I,
    )
    if m_parc:
        pagamento = m_parc.group(1).strip()
    elif re.search(r"\bpix\b|à\s+vista|a\s+vista", texto, re.I):
        pagamento = "Opção à vista / Pix"

    return {"frete": frete, "pagamento": pagamento}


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
    texto = re.sub(r"(\d+)\s+(g|kg|ml|l|w|gb|tb|pol|un|unidades|bocas)\b", r"\1\2", texto)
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
    """
    Mantém apenas ofertas que correspondem com alta precisão ao nome buscado,
    exigindo presença dos números/códigos de modelo e bloqueando peças/acessórios.
    """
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

        # Descarta peças e acessórios se o usuário não buscou por eles
        if not busca_eh_acessorio and (tokens_titulo & palavras_acessorio):
            continue

        # Exige que todos os códigos de modelo/números da busca (ex: s40t, 5bocas, 90g) estejam no título
        if modelos_busca and not modelos_busca.issubset(tokens_titulo):
            continue

        cobertura = len(tokens_busca & tokens_titulo) / len(tokens_busca)
        if cobertura >= precisao_minima:
            filtradas.append(of)

    return filtradas


def agrupar_ofertas_por_produto(ofertas: List[Dict]) -> List[Dict]:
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
                # Permite apenas se um for subconjunto exato sem números conflitantes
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
                }
            )
        else:
            if 10 <= len(oferta["titulo"]) < len(grupo_alvo["nome"]):
                grupo_alvo["nome"] = oferta["titulo"]
            chave = (oferta["loja"].lower(), round(oferta["preco"], 2))
            if chave not in grupo_alvo["_chaves_vistas"]:
                grupo_alvo["ofertas"].append(oferta)
                grupo_alvo["_chaves_vistas"].add(chave)
            if not grupo_alvo["imagem_url"] and oferta.get("imagem_url"):
                grupo_alvo["imagem_url"] = oferta["imagem_url"]

    resultado_final: List[Dict] = []
    for g in grupos:
        ofertas_ord = sorted(g["ofertas"], key=lambda x: x["preco"])
        precos = [o["preco"] for o in ofertas_ord]
        fontes = sorted({o["fonte"] for o in ofertas_ord})
        resultado_final.append(
            {
                "nome": g["nome"],
                "imagem_url": g["imagem_url"],
                "menor_preco": min(precos),
                "maior_preco": max(precos),
                "media_ofertas": round(sum(precos) / len(precos), 2),
                "fontes": fontes,
                "ofertas": ofertas_ord,
            }
        )

    resultado_final.sort(key=lambda x: x["menor_preco"])
    return resultado_final


def buscar_preco_url(
    url: str,
    nome_produto: str = "",
    serper_api_key: Optional[str] = None,
) -> Dict:
    titulo = None
    loja = urlparse(url).netloc.replace("www.", "")
    imagem_url = ""
    preco = None
    erro_http = None
    detalhes_url = {"frete": "", "pagamento": ""}

    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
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

        texto_visivel = soup.get_text(" ", strip=True)
        detalhes_url = _extrair_detalhes_compra(texto_visivel[:8000])

        if preco is None:
            match = re.search(r"R\$\s*(\d{1,3}(?:\.\d{3})*,\d{2})", texto_visivel)
            if match:
                preco = limpar_preco(match.group(1))
    except requests.RequestException as exc:
        erro_http = str(exc)

    ofertas_encontradas: List[Dict] = []
    if preco is not None:
        ofertas_encontradas.append(
            {
                "titulo": nome_produto or titulo or "Oferta Principal",
                "preco": preco,
                "loja": loja or "Loja Principal",
                "url": url,
                "imagem_url": imagem_url,
                "frete": detalhes_url["frete"],
                "pagamento": detalhes_url["pagamento"],
                "fonte": "URL Direta",
            }
        )

    termo_busca = nome_produto.strip() or (titulo if titulo and titulo != "Produto" else "")
    serper_key = serper_api_key or os.getenv("SERPER_API_KEY")
    if termo_busca and serper_key:
        res_web = buscar_precos_web(termo_busca, max_resultados=20, serper_api_key=serper_key)
        if res_web["sucesso"] and res_web["resultados"]:
            vistas = {(o["loja"].lower(), round(o["preco"], 2)) for o in ofertas_encontradas}
            for of in res_web["resultados"]:
                chave = (of["loja"].lower(), round(of["preco"], 2))
                if chave not in vistas:
                    ofertas_encontradas.append(of)
                    vistas.add(chave)

            if preco is None:
                melhor = next(
                    (r for r in res_web["resultados"] if loja and loja.split(".")[0] in r["loja"].lower()),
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
        "erro": erro_http or "Não foi possível extrair o preço automaticamente desta URL.",
    }


def _buscar_via_serper_shopping(termo: str, api_key: str, max_resultados: int = 25) -> List[Dict]:
    url = "https://google.serper.dev/shopping"
    payload = {"q": termo, "gl": "br", "hl": "pt-br", "num": max_resultados}
    headers = {"X-API-KEY": api_key.strip(), "Content-Type": "application/json"}
    resp = requests.post(url, json=payload, headers=headers, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    resultados: List[Dict] = []
    for item in data.get("shopping", [])[:max_resultados]:
        preco_val = limpar_preco(str(item.get("price", "")))
        link = item.get("link") or ""
        img = item.get("imageUrl") or item.get("thumbnailUrl") or item.get("thumbnail") or ""
        delivery = item.get("delivery") or ""
        extras = " ".join(str(x) for x in (item.get("extensions") or []))
        det = _extrair_detalhes_compra(f"{delivery} {extras} {item.get('snippet', '')}")
        frete_txt = delivery or det["frete"]
        if preco_val and link:
            resultados.append(
                {
                    "titulo": str(item.get("title", termo))[:100],
                    "preco": preco_val,
                    "loja": item.get("source") or urlparse(link).netloc.replace("www.", ""),
                    "url": link,
                    "imagem_url": img,
                    "frete": frete_txt,
                    "pagamento": det["pagamento"],
                    "fonte": "Google Shopping",
                }
            )
    return resultados


def _buscar_via_serper_marketplaces(termo: str, api_key: str) -> List[Dict]:
    url = "https://google.serper.dev/search"
    query = (
        f'"{termo}" (site:mercadolivre.com.br OR site:amazon.com.br OR '
        f"site:shopee.com.br OR site:magazineluiza.com.br OR site:kabum.com.br)"
    )
    payload = {"q": query, "gl": "br", "hl": "pt-br", "num": 15}
    headers = {"X-API-KEY": api_key.strip(), "Content-Type": "application/json"}
    resp = requests.post(url, json=payload, headers=headers, timeout=TIMEOUT)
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
        loja_nome = next((nome for dom, nome in mapa_lojas.items() if dom in dominio), dominio)

        texto = f"{item.get('title', '')} {item.get('snippet', '')}"
        preco_val = None
        if item.get("priceRange"):
            preco_val = limpar_preco(str(item["priceRange"]))
        if not preco_val:
            match = re.search(r"R\$\s*(\d{1,3}(?:\.\d{3})*,\d{2})", texto)
            if match:
                preco_val = limpar_preco(match.group(1))

        det = _extrair_detalhes_compra(texto)
        if preco_val and link:
            resultados.append(
                {
                    "titulo": str(item.get("title", termo)).split(" - ")[0].split(" | ")[0][:100],
                    "preco": preco_val,
                    "loja": loja_nome,
                    "url": link,
                    "imagem_url": item.get("thumbnailUrl") or "",
                    "frete": det["frete"],
                    "pagamento": det["pagamento"],
                    "fonte": loja_nome,
                }
            )
    return resultados


def _buscar_via_serpapi(termo: str, api_key: str, max_resultados: int) -> List[Dict]:
    params = {
        "engine": "google_shopping",
        "q": termo,
        "gl": "br",
        "hl": "pt",
        "api_key": api_key.strip(),
    }
    resp = requests.get("https://serpapi.com/search.json", params=params, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    resultados: List[Dict] = []
    for item in data.get("shopping_results", [])[:max_resultados]:
        preco_val = item.get("extracted_price") or limpar_preco(str(item.get("price", "")))
        link = item.get("product_link") or item.get("link") or ""
        img = item.get("thumbnail") or ""
        det = _extrair_detalhes_compra(f"{item.get('delivery', '')} {item.get('snippet', '')}")
        if preco_val and link:
            resultados.append(
                {
                    "titulo": str(item.get("title", termo))[:100],
                    "preco": round(float(preco_val), 2),
                    "loja": item.get("source") or "Google Shopping",
                    "url": link,
                    "imagem_url": img,
                    "frete": item.get("delivery") or det["frete"],
                    "pagamento": det["pagamento"],
                    "fonte": "Google Shopping (SerpApi)",
                }
            )
    return resultados


def _buscar_via_mercadolivre_html(termo: str, max_resultados: int) -> List[Dict]:
    slug = quote_plus(termo).replace("+", "-")
    url = f"https://lista.mercadolivre.com.br/{slug}"
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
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
        det = _extrair_detalhes_compra(card.get_text(" ", strip=True))
        if preco_val:
            resultados.append(
                {
                    "titulo": titulo_el.get_text(strip=True)[:100],
                    "preco": preco_val,
                    "loja": "Mercado Livre",
                    "url": link_el["href"],
                    "imagem_url": img_url,
                    "frete": det["frete"],
                    "pagamento": det["pagamento"],
                    "fonte": "Mercado Livre",
                }
            )
        if len(resultados) >= max_resultados:
            break
    return resultados


def _buscar_via_comparador_html(termo: str, dominio: str, nome_fonte: str, max_resultados: int) -> List[Dict]:
    url = f"https://www.{dominio}/search?q={quote_plus(termo)}"
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    if resp.status_code != 200:
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    resultados: List[Dict] = []
    cards = soup.select("[data-testid='product-card'], article, div[class*='ProductCard']")
    for card in cards:
        texto = card.get_text(" ", strip=True)
        preco_match = re.search(r"R\$\s*\d{1,3}(?:\.\d{3})*,\d{2}", texto)
        titulo_el = card.select_one("h2, h3, [data-testid='product-card::name']")
        link_el = card.find("a", href=True)
        img_el = card.find("img")
        if not (preco_match and link_el):
            continue
        preco_val = limpar_preco(preco_match.group(0))
        href = link_el["href"]
        if href.startswith("/"):
            href = f"https://www.{dominio}{href}"
        img_url = ""
        if img_el:
            img_url = img_el.get("src") or img_el.get("data-src") or ""
        det = _extrair_detalhes_compra(texto)
        if preco_val:
            resultados.append(
                {
                    "titulo": (titulo_el.get_text(strip=True) if titulo_el else termo)[:100],
                    "preco": preco_val,
                    "loja": nome_fonte,
                    "url": href,
                    "imagem_url": img_url,
                    "frete": det["frete"],
                    "pagamento": det["pagamento"],
                    "fonte": nome_fonte,
                }
            )
        if len(resultados) >= max_resultados:
            break
    return resultados


def buscar_precos_web(
    termo: str,
    max_resultados: int = 25,
    serper_api_key: Optional[str] = None,
    serpapi_key: Optional[str] = None,
) -> Dict:
    termo = termo.strip()
    if not termo:
        return {"sucesso": False, "resultados": [], "grupos": [], "fontes_ativas": [], "erro": "Informe um termo de busca."}

    serper_key = serper_api_key or os.getenv("SERPER_API_KEY")
    serp_key = serpapi_key or os.getenv("SERPAPI_KEY")

    tarefas = []
    with ThreadPoolExecutor(max_workers=5) as executor:
        if serper_key:
            tarefas.append(executor.submit(_buscar_via_serper_shopping, termo, serper_key, max_resultados))
            tarefas.append(executor.submit(_buscar_via_serper_marketplaces, termo, serper_key))
        elif serp_key:
            tarefas.append(executor.submit(_buscar_via_serpapi, termo, serp_key, max_resultados))

        tarefas.append(executor.submit(_buscar_via_comparador_html, termo, "buscape.com.br", "Buscapé", 8))
        tarefas.append(executor.submit(_buscar_via_comparador_html, termo, "zoom.com.br", "Zoom", 8))
        tarefas.append(executor.submit(_buscar_via_mercadolivre_html, termo, 8))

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
            "erro": "Nenhuma oferta encontrada para esse termo no momento.",
        }

    # Filtro de alta precisão (~95%) pelo nome exato/modelos buscados, com fallback para 75% se ficar vazio
    resultados = filtrar_por_relevancia(termo, resultados_brutos, precisao_minima=0.85)
    if not resultados:
        resultados = filtrar_por_relevancia(termo, resultados_brutos, precisao_minima=0.70)

    if not resultados:
        return {
            "sucesso": False,
            "resultados": [],
            "grupos": [],
            "fontes_ativas": [],
            "erro": "Nenhum anúncio correspondeu exatamente ao nome pesquisado. Tente incluir ou ajustar a marca/modelo.",
        }

    resultados.sort(key=lambda x: x["preco"])
    grupos = agrupar_ofertas_por_produto(resultados)
    fontes_ativas = sorted({r["fonte"] for r in resultados})

    return {
        "sucesso": True,
        "resultados": resultados,
        "grupos": grupos,
        "fontes_ativas": fontes_ativas,
        "erro": None,
    }
