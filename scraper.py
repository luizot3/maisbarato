import json
import os
import re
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

TIMEOUT = 12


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
    Faz uma requisição ao vivo para a URL informada e tenta extrair o preço
    usando JSON-LD, meta tags, seletores CSS comuns e regex de R$.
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
            "erro": f"Erro ao acessar a URL: {exc}",
        }

    soup = BeautifulSoup(resp.text, "html.parser")
    titulo = soup.title.get_text(strip=True) if soup.title else "Produto"
    loja = urlparse(url).netloc.replace("www.", "")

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
        "erro": None,
    }


def _buscar_via_serper(termo: str, api_key: str, max_resultados: int) -> List[Dict]:
    """Consulta o Google Shopping oficial via Serper.dev (2.500 buscas grátis)."""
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
        if preco_val and link:
            resultados.append(
                {
                    "titulo": str(item.get("title", termo))[:90],
                    "preco": preco_val,
                    "loja": item.get("source") or urlparse(link).netloc.replace("www.", ""),
                    "url": link,
                    "fonte": "Google Shopping (Serper)",
                }
            )
    return resultados


def _buscar_via_serpapi(termo: str, api_key: str, max_resultados: int) -> List[Dict]:
    """Consulta o Google Shopping via SerpApi (250 buscas grátis/mês)."""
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
        if preco_val and link:
            resultados.append(
                {
                    "titulo": str(item.get("title", termo))[:90],
                    "preco": round(float(preco_val), 2),
                    "loja": item.get("source") or "Google Shopping",
                    "url": link,
                    "fonte": "Google Shopping (SerpApi)",
                }
            )
    return resultados


def _buscar_via_mercadolivre_html(termo: str, max_resultados: int) -> List[Dict]:
    """Fallback direto na busca HTML do Mercado Livre Brasil."""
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
        if not (titulo_el and link_el and preco_el):
            continue
        centavos_el = card.select_one(".andes-money-amount__cents")
        preco_txt = preco_el.get_text(strip=True).replace(".", "")
        if centavos_el:
            preco_txt = f"{preco_txt},{centavos_el.get_text(strip=True)}"
        else:
            preco_txt = f"{preco_txt},00"
        preco_val = limpar_preco(preco_txt)
        if preco_val:
            resultados.append(
                {
                    "titulo": titulo_el.get_text(strip=True)[:90],
                    "preco": preco_val,
                    "loja": "Mercado Livre",
                    "url": link_el["href"],
                    "fonte": "Mercado Livre",
                }
            )
        if len(resultados) >= max_resultados:
            break
    return resultados


def _buscar_via_buscape_html(termo: str, max_resultados: int) -> List[Dict]:
    """Fallback direto no comparador Buscapé."""
    url = f"https://www.buscape.com.br/search?q={quote_plus(termo)}"
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    if resp.status_code != 200:
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    resultados: List[Dict] = []
    for card in soup.select("[data-testid='product-card'], div.ProductCard_ProductCard__"):
        texto = card.get_text(" ", strip=True)
        preco_match = re.search(r"R\$\s*\d{1,3}(?:\.\d{3})*,\d{2}", texto)
        titulo_el = card.select_one("h2, [data-testid='product-card::name']")
        link_el = card.find("a", href=True)
        if not (preco_match and link_el):
            continue
        preco_val = limpar_preco(preco_match.group(0))
        href = link_el["href"]
        if href.startswith("/"):
            href = "https://www.buscape.com.br" + href
        if preco_val:
            resultados.append(
                {
                    "titulo": (titulo_el.get_text(strip=True) if titulo_el else termo)[:90],
                    "preco": preco_val,
                    "loja": "Buscapé",
                    "url": href,
                    "fonte": "Buscapé",
                }
            )
        if len(resultados) >= max_resultados:
            break
    return resultados


def buscar_precos_web(
    termo: str,
    max_resultados: int = 8,
    serper_api_key: Optional[str] = None,
    serpapi_key: Optional[str] = None,
) -> Dict:
    """
    Realiza busca ao vivo por preços do produto:
    1) Usa Serper.dev ou SerpApi (Google Shopping oficial) se houver chave configurada.
    2) Caso contrário, tenta busca direta em comparadores/lojas (Mercado Livre e Buscapé).
    """
    termo = termo.strip()
    if not termo:
        return {"sucesso": False, "resultados": [], "erro": "Informe um termo de busca."}

    serper_key = serper_api_key or os.getenv("SERPER_API_KEY")
    serp_key = serpapi_key or os.getenv("SERPAPI_KEY")

    resultados: List[Dict] = []

    if serper_key:
        try:
            resultados = _buscar_via_serper(termo, serper_key, max_resultados)
        except requests.RequestException as exc:
            return {
                "sucesso": False,
                "resultados": [],
                "erro": f"Erro ao consultar Serper.dev: {exc}",
            }

    if not resultados and serp_key:
        try:
            resultados = _buscar_via_serpapi(termo, serp_key, max_resultados)
        except requests.RequestException as exc:
            return {
                "sucesso": False,
                "resultados": [],
                "erro": f"Erro ao consultar SerpApi: {exc}",
            }

    if not resultados:
        for fn in (_buscar_via_mercadolivre_html, _buscar_via_buscape_html):
            try:
                resultados.extend(fn(termo, max_resultados))
            except requests.RequestException:
                continue
            if len(resultados) >= max_resultados:
                break

    if not resultados:
        return {
            "sucesso": False,
            "resultados": [],
            "erro": (
                "Os servidores na nuvem (como o Streamlit Cloud) costumam ser bloqueados por "
                "buscadores sem chave de API. Para liberar o Google Shopping ao vivo de forma "
                "gratuita (2.500 buscas sem cartão), crie uma chave em serper.dev e cole no "
                "campo 'Configurar chave do Google Shopping' logo acima."
            ),
        }

    resultados.sort(key=lambda x: x["preco"])
    return {"sucesso": True, "resultados": resultados[:max_resultados], "erro": None}
