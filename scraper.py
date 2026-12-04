import json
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
    # Procura padrão brasileiro (1.234,56) ou internacional (1234.56)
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
        ".andes-money-amount__fraction",  # Mercado Livre
        ".a-price .a-offscreen",          # Amazon
        "[data-testid='price-value']",    # Magalu / varejo moderno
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
        # Fallback: primeira ocorrência clara de R$ no texto visível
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


def buscar_precos_web(termo: str, max_resultados: int = 8) -> Dict:
    """
    Realiza uma busca ao vivo por preços do produto na web (via Google Shopping/Search
    ou DuckDuckGo HTML como fallback) extraindo títulos, preços em R$ e links.
    """
    termo = termo.strip()
    if not termo:
        return {"sucesso": False, "resultados": [], "erro": "Informe um termo de busca."}

    resultados: List[Dict] = []

    # 1. Tentativa via Google Search (tbm=shop para Google Shopping)
    google_url = f"https://www.google.com/search?q={quote_plus(termo)}&tbm=shop&hl=pt-BR&gl=br"
    try:
        resp = requests.get(google_url, headers=HEADERS, timeout=TIMEOUT)
        if resp.status_code == 200 and "unusual traffic" not in resp.text.lower():
            soup = BeautifulSoup(resp.text, "html.parser")
            # Seletores comuns em respostas HTML do Google Shopping
            cards = soup.select("div.sh-dgr__content, div.sh-dlr__list-result, div.KZmu8e")
            for card in cards:
                texto_card = card.get_text(" ", strip=True)
                preco_match = re.search(r"R\$\s*\d{1,3}(?:\.\d{3})*,\d{2}", texto_card)
                if not preco_match:
                    continue
                preco_val = limpar_preco(preco_match.group(0))
                titulo_el = card.select_one("h3, h4, .tAxDx")
                link_el = card.find("a", href=True)
                titulo = titulo_el.get_text(strip=True) if titulo_el else termo
                link = link_el["href"] if link_el else google_url
                if link.startswith("/url?q="):
                    link = link.split("/url?q=")[1].split("&")[0]
                elif link.startswith("/"):
                    link = "https://www.google.com" + link

                if preco_val:
                    resultados.append(
                        {
                            "titulo": titulo[:90],
                            "preco": preco_val,
                            "loja": urlparse(link).netloc.replace("www.", "") or "Google Shopping",
                            "url": link,
                            "fonte": "Google Shopping",
                        }
                    )
                if len(resultados) >= max_resultados:
                    break
    except requests.RequestException:
        pass

    # 2. Fallback via DuckDuckGo HTML (útil quando o Google exige CAPTCHA)
    if not resultados:
        ddg_url = f"https://html.duckduckgo.com/html/?q={quote_plus(termo + ' preço R$')}"
        try:
            resp = requests.get(ddg_url, headers=HEADERS, timeout=TIMEOUT)
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "html.parser")
                for item in soup.select(".result"):
                    titulo_el = item.select_one(".result__a")
                    snippet_el = item.select_one(".result__snippet")
                    if not titulo_el:
                        continue
                    texto_bloco = f"{titulo_el.get_text(' ', strip=True)} {snippet_el.get_text(' ', strip=True) if snippet_el else ''}"
                    preco_match = re.search(r"R\$\s*\d{1,3}(?:\.\d{3})*,\d{2}", texto_bloco)
                    preco_val = limpar_preco(preco_match.group(0)) if preco_match else None
                    link = titulo_el.get("href", "")
                    if preco_val and link:
                        resultados.append(
                            {
                                "titulo": titulo_el.get_text(strip=True)[:90],
                                "preco": preco_val,
                                "loja": urlparse(link).netloc.replace("www.", ""),
                                "url": link,
                                "fonte": "Busca Web",
                            }
                        )
                    if len(resultados) >= max_resultados:
                        break
        except requests.RequestException as exc:
            return {
                "sucesso": False,
                "resultados": [],
                "erro": f"Não foi possível consultar os buscadores no momento: {exc}",
            }

    if not resultados:
        return {
            "sucesso": False,
            "resultados": [],
            "erro": (
                "Nenhum preço retornado diretamente pelo buscador (o Google pode ter bloqueado "
                "temporariamente requisições automatizadas). Você ainda pode colar a URL direta da loja na aba lateral."
            ),
        }

    resultados.sort(key=lambda x: x["preco"])
    return {"sucesso": True, "resultados": resultados, "erro": None}
