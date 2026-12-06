import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

DB_PATH = Path(__file__).parent / "precos.db"


@contextmanager
def get_connection(db_path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA busy_timeout = 10000;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _garantir_coluna(conn: sqlite3.Connection, tabela: str, coluna: str, definicao: str) -> None:
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({tabela})").fetchall()}
    if coluna not in cols:
        conn.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {definicao};")


def init_db(db_path: Path = DB_PATH) -> None:
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS produtos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                url TEXT NOT NULL,
                loja TEXT DEFAULT '',
                preco_alvo REAL,
                imagem_url TEXT DEFAULT '',
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS historico_precos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                produto_id INTEGER NOT NULL,
                preco REAL NOT NULL,
                fonte TEXT DEFAULT 'Web Scraping',
                url_oferta TEXT DEFAULT '',
                moeda TEXT DEFAULT 'BRL',
                coletado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (produto_id) REFERENCES produtos (id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_hist_prod_data
            ON historico_precos (produto_id, coletado_em, preco);
            """
        )
        _garantir_coluna(conn, "produtos", "imagem_url", "TEXT DEFAULT ''")
        _garantir_coluna(conn, "historico_precos", "url_oferta", "TEXT DEFAULT ''")


def adicionar_produto(
    nome: str,
    url: str,
    loja: str = "",
    preco_alvo: Optional[float] = None,
    imagem_url: str = "",
    db_path: Path = DB_PATH,
) -> int:
    nome_limpo = " ".join(nome.strip().split())
    with get_connection(db_path) as conn:
        existente = conn.execute(
            "SELECT id, imagem_url FROM produtos WHERE LOWER(TRIM(nome)) = LOWER(?)",
            (nome_limpo,),
        ).fetchone()
        if existente:
            if imagem_url and not existente["imagem_url"]:
                conn.execute(
                    "UPDATE produtos SET imagem_url = ? WHERE id = ?",
                    (imagem_url.strip(), existente["id"]),
                )
            return existente["id"]

        cursor = conn.execute(
            """
            INSERT INTO produtos (nome, url, loja, preco_alvo, imagem_url)
            VALUES (?, ?, ?, ?, ?)
            """,
            (nome_limpo, url.strip(), loja.strip(), preco_alvo, imagem_url.strip()),
        )
        return cursor.lastrowid


def atualizar_imagem_produto(produto_id: int, imagem_url: str, db_path: Path = DB_PATH) -> None:
    if not imagem_url:
        return
    with get_connection(db_path) as conn:
        conn.execute(
            "UPDATE produtos SET imagem_url = ? WHERE id = ?",
            (imagem_url.strip(), produto_id),
        )


def listar_produtos(db_path: Path = DB_PATH) -> List[Dict]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT p.*,
                   (SELECT h.preco
                    FROM historico_precos h
                    WHERE h.produto_id = p.id
                    ORDER BY h.coletado_em DESC, h.preco ASC, h.id DESC
                    LIMIT 1) AS ultimo_preco,
                   (SELECT AVG(h.preco)
                    FROM historico_precos h
                    WHERE h.produto_id = p.id) AS media_historica,
                   (SELECT MIN(h.preco)
                    FROM historico_precos h
                    WHERE h.produto_id = p.id) AS menor_preco,
                   (SELECT COUNT(*)
                    FROM historico_precos h
                    WHERE h.produto_id = p.id) AS total_registros
            FROM produtos p
            ORDER BY p.criado_em DESC, p.id DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def remover_produto(produto_id: int, db_path: Path = DB_PATH) -> None:
    with get_connection(db_path) as conn:
        conn.execute("DELETE FROM produtos WHERE id = ?", (produto_id,))


def registrar_preco(
    produto_id: int,
    preco: float,
    fonte: str = "Web Scraping",
    url_oferta: str = "",
    coletado_em: Optional[str] = None,
    db_path: Path = DB_PATH,
) -> int:
    timestamp = coletado_em or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    preco_arred = round(float(preco), 2)
    dia = timestamp[:10]
    with get_connection(db_path) as conn:
        dup = conn.execute(
            """
            SELECT id FROM historico_precos
            WHERE produto_id = ? AND preco = ? AND fonte = ? AND SUBSTR(coletado_em, 1, 10) = ?
            LIMIT 1
            """,
            (produto_id, preco_arred, fonte, dia),
        ).fetchone()
        if dup:
            return dup["id"]

        cursor = conn.execute(
            """
            INSERT INTO historico_precos (produto_id, preco, fonte, url_oferta, coletado_em)
            VALUES (?, ?, ?, ?, ?)
            """,
            (produto_id, preco_arred, fonte, url_oferta.strip(), timestamp),
        )
        return cursor.lastrowid


def registrar_precos_em_lote(
    produto_id: int,
    itens: List[Tuple[float, str, str, Optional[str]]],
    db_path: Path = DB_PATH,
) -> None:
    """Insere múltiplos preços em uma única transação evitando duplicatas no mesmo dia."""
    if not itens:
        return
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_connection(db_path) as conn:
        for preco, fonte, url_oferta, coletado_em in itens:
            ts = coletado_em or agora
            preco_arred = round(float(preco), 2)
            dia = ts[:10]
            dup = conn.execute(
                """
                SELECT id FROM historico_precos
                WHERE produto_id = ? AND preco = ? AND fonte = ? AND SUBSTR(coletado_em, 1, 10) = ?
                LIMIT 1
                """,
                (produto_id, preco_arred, fonte, dia),
            ).fetchone()
            if not dup:
                conn.execute(
                    """
                    INSERT INTO historico_precos (produto_id, preco, fonte, url_oferta, coletado_em)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (produto_id, preco_arred, fonte, (url_oferta or "").strip(), ts),
                )


def obter_historico(produto_id: int, db_path: Path = DB_PATH) -> List[Dict]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, produto_id, preco, fonte, url_oferta, moeda, coletado_em
            FROM historico_precos
            WHERE produto_id = ?
            ORDER BY coletado_em ASC, id ASC
            """,
            (produto_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def calcular_estatisticas(produto_id: int, db_path: Path = DB_PATH) -> Dict:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT preco, coletado_em
            FROM historico_precos
            WHERE produto_id = ?
            ORDER BY coletado_em ASC, id ASC
            """,
            (produto_id,),
        ).fetchall()

    if not rows:
        return {
            "total_registros": 0,
            "preco_atual": None,
            "media_historica": None,
            "mediana_historica": None,
            "preco_minimo": None,
            "data_menor_preco": None,
            "preco_maximo": None,
            "data_maior_preco": None,
            "variacao_media_pct": None,
            "ultima_atualizacao": None,
        }

    precos = [float(r["preco"]) for r in rows]
    total = len(precos)
    ultima_data = rows[-1]["coletado_em"]
    precos_ultima_data = [float(r["preco"]) for r in rows if r["coletado_em"] == ultima_data]
    preco_atual = min(precos_ultima_data)
    precos_ord = sorted(precos)

    meio = total // 2
    mediana = precos_ord[meio] if total % 2 == 1 else (precos_ord[meio - 1] + precos_ord[meio]) / 2.0

    if total >= 4 and mediana > 0:
        filtrados = [p for p in precos if 0.4 * mediana <= p <= 2.0 * mediana]
        media = sum(filtrados) / len(filtrados) if filtrados else sum(precos) / total
    else:
        media = sum(precos) / total

    menor_row = min(rows, key=lambda r: float(r["preco"]))
    maior_row = max(rows, key=lambda r: float(r["preco"]))
    variacao = ((preco_atual - media) / media) * 100 if media > 0 else 0.0

    return {
        "total_registros": total,
        "preco_atual": round(preco_atual, 2),
        "media_historica": round(media, 2),
        "mediana_historica": round(mediana, 2),
        "preco_minimo": round(float(menor_row["preco"]), 2),
        "data_menor_preco": menor_row["coletado_em"],
        "preco_maximo": round(float(maior_row["preco"]), 2),
        "data_maior_preco": maior_row["coletado_em"],
        "variacao_media_pct": round(variacao, 2),
        "ultima_atualizacao": rows[-1]["coletado_em"],
    }


def carregar_dados_exemplo(db_path: Path = DB_PATH) -> bool:
    if listar_produtos(db_path):
        return False

    exemplos = [
        {
            "nome": "Fone de Ouvido Bluetooth WH-1000XM5 (Exemplo)",
            "url": "https://www.exemplo.com.br/fone-wh1000xm5",
            "loja": "Várias lojas",
            "preco_alvo": 1850.00,
            "precos": [
                (2199.90, "Amazon"),
                (2149.00, "Mercado Livre"),
                (2050.00, "Amazon"),
                (1980.00, "Magalu"),
                (1899.90, "Mercado Livre"),
                (1829.00, "Amazon"),
            ],
        },
        {
            "nome": 'Monitor Gamer 27" IPS 144Hz (Exemplo)',
            "url": "https://www.exemplo.com.br/monitor-27-144hz",
            "loja": "Várias lojas",
            "preco_alvo": 1100.00,
            "precos": [
                (1299.00, "Kabum"),
                (1249.90, "Amazon"),
                (1289.00, "Kabum"),
                (1199.00, "Pichau"),
                (1149.00, "Amazon"),
                (1179.00, "Kabum"),
            ],
        },
    ]

    agora = datetime.now()
    for item in exemplos:
        pid = adicionar_produto(
            nome=item["nome"],
            url=item["url"],
            loja=item["loja"],
            preco_alvo=item["preco_alvo"],
            db_path=db_path,
        )
        total = len(item["precos"])
        lote = [
            (
                preco,
                fonte,
                "",
                (agora - timedelta(days=(total - idx) * 3)).strftime("%Y-%m-%d %H:%M:%S"),
            )
            for idx, (preco, fonte) in enumerate(item["precos"])
        ]
        registrar_precos_em_lote(pid, lote, db_path=db_path)
    return True
