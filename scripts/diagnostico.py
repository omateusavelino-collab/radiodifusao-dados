"""Diagnostico do BI: grava em data/diagnostico/ o que o Power BI publico entrega hoje.

Gera:
  esquema.txt     tabelas e colunas do modelo (confere nomes)
  medidas.txt     as medidas do BI (totais que o proprio BI mostra)
  brasil.csv      tabela 'Outorgas Join Brasil' completa (~30 mil linhas, base de estacoes)
  relatorio.txt   resumo + comparacao com o que o painel usa hoje (data/muns.json e data/outorgas.csv)

Uso: python scripts/diagnostico.py     (nao altera nenhum arquivo fora de data/diagnostico/)
Variavel opcional: PAGINA (linhas por pagina, padrao 500).
"""
import datetime as dt, json, os, sys, traceback
import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import extrair as X  # reaproveita URL, chave, cabecalhos, pedir() e decodificar()

SAIDA = "data/diagnostico"
PAGINA = int(os.environ.get("PAGINA", "500"))
URL_ESQUEMA = "https://wabi-brazil-south-b-primary-api.analysis.windows.net/public/reports/conceptualschema"

# ---- mesma consulta que o proprio relatorio faz para a tabela da pagina "Outorgas Total Brasil" ----
BRASIL = "Outorgas Join Brasil"
DE_BRASIL = [{"Name": "o", "Entity": BRASIL, "Type": 0}, {"Name": "i", "Entity": "IBGE", "Type": 0}]
# (fonte, propriedade, nome interno, apelido no BI, coluna no csv)
COLS_BRASIL = [
    ("o", "Tipo", f"{BRASIL}.Tipo", "Tipo", "tipo"),
    ("o", "srd_planobasico_CodMunicipio", f"{BRASIL}.srd_planobasico_CodMunicipio", "IBGE", "ibge"),
    ("o", "srd_planobasico_SiglaUF", f"{BRASIL}.srd_planobasico_SiglaUF", "UF", "uf"),
    ("o", "srd_planobasico_NomeMunicipio", f"{BRASIL}.srd_planobasico_NomeMunicipio", "Município", "municipio"),
    ("i", "pop_2022", "Sum(IBGE.pop_2022)", "População 2022", "pop_2022"),
    ("o", "cnpj", f"{BRASIL}.cnpj", "CNPJ", "cnpj"),
    ("o", "licensee", f"{BRASIL}.licensee", "Entidade", "entidade"),
    ("o", "SiglaServico", f"{BRASIL}.SiglaServico", "Serviço", "servico"),
    ("o", "Finalidade", f"{BRASIL}.Finalidade", "Finalidade", "finalidade"),
    ("o", "NumCanal", f"{BRASIL}.NumCanal", "Canal", "canal"),
    ("o", "Status_state", f"{BRASIL}.Status_state", "Fase", "status"),
    ("o", "Outorgas Join Expansão.Data_DOU_Documento", f"{BRASIL}.Outorgas Join Expansão.Data_DOU_Documento", "Data Outorga", "data_dou"),
    ("o", "Data Licenciamento Ajustada", f"{BRASIL}.Data Licenciamento Ajustada", "Data Funcionamento", "data_licenc"),
    ("o", "NumFistel", f"{BRASIL}.NumFistel", "Fistel", "fistel"),
    ("o", "#_id", f"{BRASIL}.#_id", "#_id", "id"),
]
COLUNAS_DATA = {"data_dou", "data_licenc"}
ORDEM_BRASIL = [{"Direction": 2, "Expression": {"Column": {"Expression": {"SourceRef": {"Source": "o"}},
                                                          "Property": "Data Licenciamento Ajustada"}}}]


def _ref(fonte, prop):
    return {"Column": {"Expression": {"SourceRef": {"Source": fonte}}, "Property": prop}}


def corpo(de, select, ordem=None, janela=None):
    q = {"Version": 2, "From": de, "Select": select}
    if ordem:
        q["OrderBy"] = ordem
    binding = {"Primary": {"Groupings": [{"Projections": list(range(len(select)))}]}}
    if janela is not None:
        binding["DataReduction"] = {"DataVolume": 3, "Primary": {"Window": janela}}
    binding["Version"] = 1
    cmd = {"Query": q, "Binding": binding, "ExecutionMetricsKind": 1}
    return {"version": "1.0.0",
            "queries": [{"Query": {"Commands": [{"SemanticQueryDataShapeCommand": cmd}]}, "QueryId": ""}],
            "cancelQueries": [], "modelId": X.MODEL_ID}


def select_brasil():
    return [dict(_ref(f, p), Name=n, NativeReferenceName=a) for f, p, n, a, _ in COLS_BRASIL]


def pedir(c):
    return X.pedir(c)


def pedir_esquema():
    r = requests.post(URL_ESQUEMA, data=json.dumps({"modelIds": [X.MODEL_ID]}), headers=X.HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def escalares(ds):
    """Le o resultado de uma consulta que devolve uma unica linha de valores (medidas, contagens, datas)."""
    ph = ds["PH"][0]
    linha = ph[[k for k in ph if k.startswith("DM")][0]][0]
    esquema, c, nulo, k, saida = linha.get("S", []), list(linha.get("C", [])), linha.get("\u00d8", 0), 0, []
    for j, col in enumerate(esquema):
        if nulo & (1 << j):
            saida.append(None)
        elif col["N"] in linha:
            saida.append(linha[col["N"]])
        else:
            saida.append(c[k] if k < len(c) else None)
            k += 1
    return saida


def para_data(v):
    if v is None:
        return ""
    if isinstance(v, (int, float)):
        return (dt.datetime(1970, 1, 1) + dt.timedelta(milliseconds=v)).strftime("%Y-%m-%d")
    return str(v)[:10]


def paginar(de, select, ordem, max_pag=400):
    linhas, restart, vistos = [], None, set()
    for pagina in range(1, max_pag + 1):
        janela = {"Count": PAGINA}
        if restart:
            janela["RestartTokens"] = restart
        ds = X.ler_resposta(pedir(corpo(de, select, ordem, janela)), None)
        novas = X.decodificar(ds, select)
        if pagina == 1:
            print("  amostra:", novas[:1], flush=True)
        linhas.extend(novas)
        print(f"  pagina {pagina}: +{len(novas)} (total {len(linhas)})", flush=True)
        rt = ds.get("RT")
        if len(novas) < PAGINA or not novas:
            break
        if not rt:
            raise RuntimeError("O BI nao devolveu o marcador de proxima pagina (RT). Paginacao interrompida.")
        chave = json.dumps(rt)
        if chave in vistos:
            print("  aviso: paginacao repetiu, encerrando")
            break
        vistos.add(chave)
        restart = rt
    return linhas


# ------------------------------------------------------------------ passos
def passo_esquema(R, ctx):
    j = pedir_esquema()
    linhas, medidas, tabelas = [], [], []
    for s in j.get("schemas", []):
        for e in s["schema"].get("Entities", []):
            tabelas.append(e["Name"])
            linhas.append(f"\nTABELA: {e['Name']}")
            for p in e.get("Properties", []):
                linhas.append(f"    [{'medida' if 'Measure' in p else 'coluna'}] {p['Name']}")
                if e["Name"] == "Medidas" and "Measure" in p:
                    medidas.append(p["Name"])
    open(f"{SAIDA}/esquema.txt", "w", encoding="utf-8").write("\n".join(linhas).strip() + "\n")
    ctx["medidas"] = medidas
    R.append("TABELAS DO MODELO: " + ", ".join(tabelas))
    R.append("  'Outorgas Join' (nome que o extrair.py usava) existe? " + ("SIM" if "Outorgas Join" in tabelas else "NAO"))
    R.append("  'Outorgas Join Expansão' existe? " + ("SIM" if "Outorgas Join Expansão" in tabelas else "NAO"))


def passo_data_bi(R, ctx):
    sel = [{"Min": {"Expression": {"Column": {"Expression": {"SourceRef": {"Source": "q"}}, "Property": "Data Atualização.Data Atualização"}},
                    "IncludeAllTypes": 1}, "Name": "Min(expr.Data Atualização.Data Atualização)"}]
    de = [{"Name": "q", "Expression": {"Subquery": {"Query": {
        "Version": 2, "From": [{"Name": "d", "Entity": "Data Atualização", "Type": 0}],
        "Select": [{"Column": {"Expression": {"SourceRef": {"Source": "d"}}, "Property": "Data Atualização"},
                    "Name": "Data Atualização.Data Atualização"}],
        "OrderBy": [{"Direction": 1, "Expression": {"Column": {"Expression": {"SourceRef": {"Source": "d"}}, "Property": "Data Atualização"}}}]}}},
        "Type": 2}]
    v = escalares(X.ler_resposta(pedir(corpo(de, sel)), None))[0]
    ctx["data_bi"] = para_data(v)
    R.append(f"DATA DE ATUALIZACAO DO BI: {ctx['data_bi']}")


def passo_medidas(R, ctx):
    nomes = ctx.get("medidas") or []
    if not nomes:
        raise RuntimeError("sem lista de medidas (passo do esquema falhou)")
    sel = [{"Measure": {"Expression": {"SourceRef": {"Source": "m"}}, "Property": n},
            "Name": f"Medidas.{n}", "NativeReferenceName": n} for n in nomes]
    j = pedir(corpo([{"Name": "m", "Entity": "Medidas", "Type": 0}], sel))
    rotulos = [x["Name"].replace("Medidas.", "", 1) for x in j["results"][0]["result"]["data"]["descriptor"]["Select"]]
    vals = escalares(X.ler_resposta(j, None))
    linhas = [f"{n}: {v}" for n, v in zip(rotulos, vals)]
    open(f"{SAIDA}/medidas.txt", "w", encoding="utf-8").write("\n".join(linhas) + "\n")
    R.append("MEDIDAS DO BI (totais do proprio BI):")
    R.extend("  " + l for l in linhas)


def passo_total_brasil(R, ctx):
    sel = [{"Aggregation": {"Expression": _ref("o", "#_id"), "Function": 5},
            "Name": f"Min({BRASIL}.#_id)", "NativeReferenceName": "Contagem de #_id"}]
    v = escalares(X.ler_resposta(pedir(corpo([{"Name": "o", "Entity": BRASIL, "Type": 0}], sel)), None))[0]
    ctx["total_brasil"] = v
    R.append(f"'{BRASIL}': total segundo o BI = {v}")


def passo_baixar_brasil(R, ctx):
    linhas = paginar(DE_BRASIL, select_brasil(), ORDEM_BRASIL)
    import csv
    cols = [c[4] for c in COLS_BRASIL]
    tmp = f"{SAIDA}/brasil.csv.tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for l in linhas:
            w.writerow(["" if v is None else (para_data(v) if cols[i] in COLUNAS_DATA else v) for i, v in enumerate(l)])
    os.replace(tmp, f"{SAIDA}/brasil.csv")
    R.append(f"'{BRASIL}' baixada: {len(linhas)} linhas lidas -> {SAIDA}/brasil.csv")


def passo_analise(R, ctx):
    import pandas as pd
    b = pd.read_csv(f"{SAIDA}/brasil.csv", dtype=str, keep_default_na=False, na_values=[""])
    R.append("")
    R.append("== ANALISE DA TABELA BRASIL ==")
    R.append(f"linhas no csv: {len(b)} | ids unicos: {b.id.nunique()} | fistel unicos: {b.fistel.nunique()} | duplicadas por id: {len(b) - b.id.nunique()}")
    if ctx.get("total_brasil") is not None:
        R.append(f"total do BI: {ctx['total_brasil']} | ids unicos baixados: {b.id.nunique()} | diferenca: {int(ctx['total_brasil']) - b.id.nunique()}")
    b = b.drop_duplicates("id")
    R.append("por Tipo:\n" + b.tipo.value_counts(dropna=False).to_string())
    R.append("Tipo x Finalidade:\n" + pd.crosstab(b.tipo, b.finalidade.fillna("(vazio)")).to_string())
    R.append("Fase (Status_state) mais frequentes:\n" + b.status.value_counts(dropna=False).head(25).to_string())
    R.append(f"sem data_dou: {b.data_dou.isna().sum()} | sem fistel: {b.fistel.isna().sum()} | sem ibge: {b.ibge.isna().sum()} | sem UF: {b.uf.isna().sum()}")
    lic, dou = b.data_licenc.dropna(), b.data_dou.dropna()
    R.append(f"data_licenc: {lic.min()} a {lic.max()} | data_dou: {dou.min()} a {dou.max()}")
    inval = b.status.fillna("").str.contains(r"-(?:C0|C5|CE-01)$", regex=True)
    R.append(f"fases que o gerar_json.py trataria como invalidas (-C0, -C5, CE-01): {int(inval.sum())}")

    # --- comparacao com o que o painel usa hoje ---
    R.append("")
    R.append("== COMPARACAO COM O PAINEL (data/muns.json) ==")
    if os.path.exists("data/muns.json"):
        muns = json.load(open("data/muns.json", encoding="utf-8"))
        nomes = ["Rádios Comunitárias", "Retransmissoras de TV", "Retransmissoras de Rádios", "Geradoras de TV", "Rádios"]
        painel = [0] * 5
        for m in muns:
            for x in m[3]:
                painel[x[0]] += x[3]
        brasil = b.tipo.value_counts()
        R.append(f"{'servico':28}{'painel hoje':>12}{'Brasil (BI)':>12}{'diferenca':>11}")
        for i, n in enumerate(nomes):
            R.append(f"{n:28}{painel[i]:>12}{int(brasil.get(n, 0)):>12}{int(brasil.get(n, 0)) - painel[i]:>11}")
        R.append(f"{'TOTAL':28}{sum(painel):>12}{len(b):>12}{len(b) - sum(painel):>11}")
        painel_ibge = {m[0] for m in muns}
        R.append(f"municipios: painel {len(painel_ibge)} | Brasil {b.ibge.nunique()} | so no Brasil {len(set(b.ibge.dropna()) - painel_ibge)} | so no painel {len(painel_ibge - set(b.ibge.dropna()))}")
    else:
        R.append("data/muns.json nao encontrado.")
    if os.path.exists("data/outorgas.csv"):
        o = pd.read_csv("data/outorgas.csv", dtype=str, keep_default_na=False, na_values=[""], usecols=["Fistel", "Status_state"])
        fo = set(o.Fistel.dropna())
        b["no_outorgas"] = b.fistel.isin(fo)
        R.append("estacoes do Brasil cujo Fistel NAO esta em data/outorgas.csv (por Tipo):\n" + b[~b.no_outorgas].tipo.value_counts().to_string())
        R.append(f"fistel de data/outorgas.csv que NAO estao no Brasil: {len(fo - set(b.fistel.dropna()))}")
    else:
        R.append("data/outorgas.csv nao encontrado.")


def main():
    os.makedirs(SAIDA, exist_ok=True)
    R = [f"DIAGNOSTICO gerado em {dt.datetime.utcnow():%Y-%m-%d %H:%M} UTC", ""]
    ctx = {}
    for nome, fn in (("esquema", passo_esquema), ("data do BI", passo_data_bi), ("medidas", passo_medidas),
                     ("total Brasil", passo_total_brasil), ("download Brasil", passo_baixar_brasil), ("analise", passo_analise)):
        print(f"\n### {nome}", flush=True)
        try:
            fn(R, ctx)
        except Exception as e:
            print(traceback.format_exc(), flush=True)
            R.append(f"[ERRO em '{nome}'] {type(e).__name__}: {str(e)[:600]}")
    open(f"{SAIDA}/relatorio.txt", "w", encoding="utf-8").write("\n".join(R) + "\n")
    print("\n" + "\n".join(R))


if __name__ == "__main__":
    main()
