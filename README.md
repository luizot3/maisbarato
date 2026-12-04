# 🏷️ Rastreador e Comparador de Preços

Projeto pessoal em Python com **Streamlit** e **SQLite** para monitorar preços de produtos, consultar valores ao vivo via web scraping, calcular a média histórica automaticamente e visualizar a evolução dos preços.

## 📁 Estrutura do Projeto

- `app.py`: Interface web (dashboard, gráficos interativos com média histórica, cadastro de produtos e busca ao vivo).
- `database.py`: Gerenciamento do banco de dados SQLite (`precos.db`), histórico completo e cálculo de estatísticas (preço atual, média, mínimo, máximo e variação).
- `scraper.py`: Coleta de preços ao vivo por URL direta (JSON-LD, meta tags, seletores e regex de `R$`) e busca comparativa na web.
- `requirements.txt`: Bibliotecas necessárias.

## 💻 Como rodar no seu computador

1. Extraia os arquivos da pasta `rastreador_precos`.
2. Abra o terminal dentro da pasta e instale as dependências:
   ```bash
   pip install -r requirements.txt
   ```
3. Inicie o site:
   ```bash
   streamlit run app.py
   ```
4. O navegador abrirá automaticamente em `http://localhost:8501`.

## ☁️ Como hospedar gratuitamente (Streamlit Community Cloud)

1. Crie uma conta gratuita no [GitHub](https://github.com/) e crie um novo repositório (por exemplo, `rastreador-precos`).
2. Envie todos os arquivos deste projeto (`app.py`, `database.py`, `scraper.py`, `requirements.txt`, `.gitignore`, `README.md`) para o repositório.
3. Acesse o [Streamlit Community Cloud](https://share.streamlit.io/) e entre com sua conta do GitHub.
4. Clique em **New app**, selecione seu repositório, deixe `Main file path` como `app.py` e clique em **Deploy**.

> **Nota sobre o banco de dados na nuvem gratuita:** No Streamlit Community Cloud, o arquivo `precos.db` é salvo no disco temporário do servidor e pode ser reiniciado se o app hibernar ou for atualizado. Você pode usar o botão **Baixar Histórico (CSV)** no painel para guardar backups ou, em uma evolução futura, conectar um banco gratuito na nuvem (como Supabase ou Turso).
