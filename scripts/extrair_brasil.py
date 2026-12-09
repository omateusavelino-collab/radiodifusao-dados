"""Baixa a tabela 'Outorgas Join Brasil' do Power BI publico (a base de estacoes do mapa) e grava data/brasil.csv.
Tambem grava a data de atualizacao do BI em data/data_bi.txt (mesma consulta que o proprio relatorio faz).

Uso: python scripts/extrair_brasil.py
Trava de seguranca: se vierem menos de 99% das linhas que o BI informa (ou menos de MIN_LINHAS), nada e gravado.
Variaveis opcionais: PAGINA (linhas por pagina, padrao 500), MIN_LINHAS (padrao 30000).
"""
import csv, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import diagnostico as D   # reaproveita as consultas ja validadas contra o navegador

MIN_LINHAS = int(os.environ.get("MIN_LINHAS", "30000"))
DESTINO = "data/brasil.csv"


def main():
    os.makedirs("data", exist_ok=True)
    ctx, R = {}, []
    D.passo_total_brasil(R, ctx)
    total = int(ctx["total_brasil"])
    print(f"O BI informa {total} linhas na tabela Brasil.", flush=True)

    linhas = D.paginar(D.DE_BRASIL, D.select_brasil(), D.ORDEM_BRASIL)
    cols = [c[4] for c in D.COLS_BRASIL]
    idx = cols.index("id")
    unicos = len({l[idx] for l in linhas})
    print(f"Baixadas {len(linhas)} linhas, {unicos} ids unicos.", flush=True)
    if unicos < MIN_LINHAS or unicos < total * 0.99:
        sys.exit(f"Poucas linhas ({unicos} ids unicos; BI informa {total}; minimo {MIN_LINHAS}). Nada foi gravado.")

    tmp = DESTINO + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for l in linhas:
            w.writerow(["" if v is None else (D.para_data(v) if cols[i] in D.COLUNAS_DATA else v) for i, v in enumerate(l)])
    os.replace(tmp, DESTINO)
    print(f"OK: {DESTINO}")

    try:
        D.passo_data_bi(R, ctx)
        if ctx.get("data_bi", "")[:4].isdigit():
            open("data/data_bi.txt", "w").write(ctx["data_bi"])
            print("Data de atualizacao do BI:", ctx["data_bi"])
    except Exception as e:
        print("Sem data de atualizacao do BI (usando a data da execucao):", str(e)[:150])


if __name__ == "__main__":
    main()
