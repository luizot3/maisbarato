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
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}

TIMEOUT = 10


def limpar_preco(valor_str: str) -> Optional[float]:
    """Converte strings como 'R$ 1.299,90' ou '1299.90' em float."""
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


def buscar_preco_url(url: str) -> Dict:
    """
    Faz uma requisição ao vivo para a URL informada e extrai preço e foto do produto.
    """
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {
            "sucesso": False,
            "preco": None,
            "titulo": None,
            "loja": urlparse(url).netloc,
            "imagem_url": "",
            "erro": f"Erro ao acessar a URL: {exc}",
        }

    soup = BeautifulSoup(resp.text, "html.parser")
    titulo = soup.title.get_text(strip=True) if soup.title else "Produto"
    loja = urlparse(url).netloc.replace("www.", "")
    imagem_url = _extrair_imagem_pagina(soup)

    preco = (
        _extrair_preco_json_ld(soup)
        or _extrair_preco_meta(soup)
        or _extrair_preco_seletores(soup)
    )

    if preco is None:
        texto = soup.get_text(" ", strip=True)
        match = re.search(r"R\$\s*(\d{1,3}(?:\.\d{3})*,\d{2})", texto)
        if match:
            preco = limpar_preco(match.group(1))

    if preco is None:
        return {
            "sucesso": False,
            "preco": None,
            "titulo": titulo,
            "loja": loja,
            "imagem_url": imagem_url,
            "erro": (
                "Página carregada, mas o preço não foi identificado automaticamente "
                "(o site pode exigir JavaScript ou proteção anti-bot)."
            ),
        }

    return {
        "sucesso": True,
        "preco": preco,
        "titulo": titulo,
        "loja": loja,
        "imagem_url": imagem_url,
        "erro": None,
    }


def _normalizar_tokens(nome: str) -> set:
    texto = unicodedata.normalize("NFKD", nome.lower()).encode("ascii", "ignore").decode("ascii")
    texto = re.sub(r"[^a-z0-9\s]", " ", texto)
    stop = {"de", "da", "do", "dos", "das", "com", "para", "e", "em", "na", "no", "a", "o", "por"}
    return {t for t in texto.split() if len(t) > 1 and t not in stop}


def agrupar_ofertas_por_produto(ofertas: List[Dict], limiar_similaridade: float = 0.55) -> List[Dict]:
    """
    Agrupa ofertas individuais por nome de produto semelhante, remove duplicadas,
    preserva a foto e ordena as ofertas de cada produto da mais barata para a mais cara.
    """
    grupos: List[Dict] = []

    for oferta in ofertas:
        tokens = _normalizar_tokens(oferta["titulo"])
        grupo_alvo = None
        melhor_sim = 0.0

        for g in grupos:
            g_tokens = g["_tokens"]
            if not tokens or not g_tokens:
                continue
            inter = len(tokens & g_tokens)
            uniao = len(tokens | g_tokens)
            sim = inter / uniao if uniao > 0 else 0.0
            if sim >= limiar_similaridade and sim > melhor_sim:
                melhor_sim = sim
                grupo_alvo = g

        if grupo_alvo is None:
            grupos.append(
                {
                    "nome": oferta["titulo"],
                    "imagem_url": oferta.get("imagem_url", ""),
                    "ofertas": [oferta],
                    "_tokens": tokens,
                    "_chaves_vistas": {(oferta["loja"].lower(), round(oferta["preco"], 2))},
                }
            )
        else:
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


def _buscar_via_serper(termo: str, api_key: str, max_resultados: int) -> List[Dict]:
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
        img = item.get("imageUrl") or item.get("thumbnail") or ""
        if preco_val and link:
            resultados.append(
                {
                    "titulo": str(item.get("title", termo))[:100],
                    "preco": preco_val,
                    "loja": item.get("source") or urlparse(link).netloc.replace("www.", ""),
                    "url": link,
                    "imagem_url": img,
                    "fonte": "Google Shopping",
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
        if preco_val and link:
            resultados.append(
                {
                    "titulo": str(item.get("title", termo))[:100],
                    "preco": round(float(preco_val), 2),
                    "loja": item.get("source") or "Google Shopping",
                    "url": link,
                    "imagem_url": img,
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
        if preco_val:
            resultados.append(
                {
                    "titulo": titulo_el.get_text(strip=True)[:100],
                    "preco": preco_val,
                    "loja": "Mercado Livre",
                    "url": link_el["href"],
                    "imagem_url": img_url,
                    "fonte": "Mercado Livre",
                }
            )
        if len(resultados) >= max_resultados:
            break
    return resultados


def _buscar_via_comparador_html(termo: str, dominio: str, nome_fonte: str, max_resultados: int) -> List[Dict]:
    """Busca ofertas em comparadores públicos brasileiros (Buscapé / Zoom)."""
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
        if preco_val:
            resultados.append(
                {
                    "titulo": (titulo_el.get_text(strip=True) if titulo_el else termo)[:100],
                    "preco": preco_val,
                    "loja": nome_fonte,
                    "url": href,
                    "imagem_url": img_url,
                    "fonte": nome_fonte,
                }
            )
        if len(resultados) >= max_resultados:
            break
    return resultados


def buscar_precos_web(
    termo: str,
    max_resultados: int = 16,
    serper_api_key: Optional[str] = None,
    serpapi_key: Optional[str] = None,
) -> Dict:
    """
    Consulta múltiplas fontes públicas em paralelo (Google Shopping, Buscapé, Zoom e Mercado Livre)
    e agrupa os resultados pelo nome do produto.
    """
    termo = termo.strip()
    if not termo:
        return {"sucesso": False, "resultados": [], "grupos": [], "fontes_ativas": [], "erro": "Informe um termo de busca."}

    serper_key = serper_api_key or os.getenv("SERPER_API_KEY")
    serp_key = serpapi_key or os.getenv("SERPAPI_KEY")

    tarefas = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        if serper_key:
            tarefas.append(executor.submit(_buscar_via_serper, termo, serper_key, max_resultados))
        elif serp_key:
            tarefas.append(executor.submit(_buscar_via_serpapi, termo, serp_key, max_resultados))

        tarefas.append(executor.submit(_buscar_via_comparador_html, termo, "buscape.com.br", "Buscapé", 8))
        tarefas.append(executor.submit(_buscar_via_comparador_html, termo, "zoom.com.br", "Zoom", 8))
        tarefas.append(executor.submit(_buscar_via_mercadolivre_html, termo, 8))

        resultados: List[Dict] = []
        for fut in as_completed(tarefas):
            try:
                res = fut.result()
                if res:
                    resultados.extend(res)
            except Exception:
                continue

    if not resultados:
        return {
            "sucesso": False,
            "resultados": [],
            "grupos": [],
            "fontes_ativas": [],
            "erro": "Nenhuma oferta encontrada para esse termo no momento.",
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
