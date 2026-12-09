"""Baixa a tabela 'Outorgas Join Brasil' do Power BI publico (a base de estacoes do mapa) e grava data/brasil.csv.
Tambem grava a data de atualizacao do BI em data/data_bi.txt e o esquema atual do BI em data/esquema_bi.txt.

SE ADAPTA AO MODELO DO BI: antes de consultar, le o esquema atual e descobre, para cada campo de que o painel precisa,
qual coluna da tabela Brasil corresponde (aceita varios nomes: 'NumFistel'/'Fistel', '#_id'/'ID', 'Data_DOU_Documento'/
'Data Outorga', etc., ignorando maiusculas, acentos e simbolos). Colunas que sumiram sao dispensadas (aviso no log);
colunas novas aparecem listadas no log e em data/esquema_bi.txt.
O csv sempre sai com o mesmo cabecalho; campo sem coluna no BI fica vazio.

Uso: python scripts/extrair_brasil.py
Trava de seguranca: se vierem menos de 99% das linhas que o BI informa (ou menos de MIN_LINHAS), nada e gravado.
Variaveis opcionais: PAGINA (linhas por pagina, padrao 500), MIN_LINHAS (padrao 30000).
"""
import csv, json, os, re, sys, unicodedata
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import diagnostico as D   # reaproveita as consultas ja validadas contra o navegador

MIN_LINHAS = int(os.environ.get("MIN_LINHAS", "30000"))
DESTINO = "data/brasil.csv"
ESQUEMA_TXT = "data/esquema_bi.txt"
ENT_PADRAO = D.BRASIL
CSV_COLS = [c[4] for c in D.COLS_BRASIL]           # cabecalho do csv fixo
APELIDO = {c[4]: c[3] for c in D.COLS_BRASIL}      # nome do campo no relatorio (NativeReferenceName)
ESSENCIAIS = {"tipo", "ibge", "uf", "municipio", "finalidade"}   # sem estes o mapa nao se sustenta

# campo -> nomes aceitos da coluna (comparados sem maiuscula, acento ou simbolo)
CAND = {
    "tipo": ["Tipo"],
    "ibge": ["srd_planobasico_CodMunicipio", "IBGE", "CodMunicipio", "Cod_Municipio", "CodIBGE", "Cod IBGE"],
    "uf": ["srd_planobasico_SiglaUF", "UF", "SiglaUF"],
    "municipio": ["srd_planobasico_NomeMunicipio", "Municipio", "NomeMunicipio"],
    "cnpj": ["cnpj"],
    "entidade": ["licensee", "Entidade"],
    "servico": ["SiglaServico", "Servico"],
    "finalidade": ["Finalidade"],
    "canal": ["NumCanal", "Canal"],
    "status": ["Status_state", "Fase", "Status"],
    "data_dou": ["Data_DOU_Documento", "Data Outorga", "DataOutorga", "Data_DOU"],
    "data_licenc": ["Data Licenciamento Ajustada", "Data Funcionamento", "DataFuncionamento", "Data Licenciamento"],
    "fistel": ["NumFistel", "Fistel"],
    "id": ["#_id", "ID", "IdEstacao"],
}
SUFIXO_OK = {"data_dou"}        # aceita colunas "emprestadas" de outra tabela: 'Outorgas Join Expansao.Data_DOU_Documento'
PALAVRAS_IMPACTO = ("cobert", "atendid", "pessoa", "impact", "habitant", "alcance")


def norm(s):
    s = unicodedata.normalize("NFKD", str(s))
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


def esquema():
    """{tabela: [colunas]} do modelo atual do BI; None se nao der para ler."""
    try:
        j = D.pedir_esquema()
        return {e["Name"]: [p["Name"] for p in e.get("Properties", []) if "Measure" not in p]
                for s in j.get("schemas", []) for e in s["schema"].get("Entities", [])}
    except Exception as e:
        print("AVISO: nao consegui ler o esquema do BI (sigo com as colunas padrao):", str(e)[:200], flush=True)
        return None


def achar(props, campo):
    np = {p: norm(p) for p in props}
    for cand in CAND[campo]:
        for p, n in np.items():
            if n == norm(cand):
                return p
    if campo in SUFIXO_OK:
        for cand in CAND[campo]:
            for p, n in np.items():
                if n.endswith(norm(cand)):
                    return p
    return None


def relatar_esquema(ents, ent):
    os.makedirs("data", exist_ok=True)
    linhas = []
    for t, cols in ents.items():
        linhas.append(f"\nTABELA: {t}")
        linhas += [f"    {c}" for c in cols]
    open(ESQUEMA_TXT, "w", encoding="utf-8").write("\n".join(linhas).strip() + "\n")
    print(f"Esquema do BI gravado em {ESQUEMA_TXT} ({len(ents)} tabelas).", flush=True)
    achados = [f"{t}.{c}" for t, cols in ents.items() for c in cols if any(k in norm(c) for k in PALAVRAS_IMPACTO)]
    if achados:
        print("ATENCAO: colunas que podem servir ao Impacto Social / municipios cobertos:", achados, flush=True)


def planejar(ents):
    """Devolve (colunas [(fonte, prop, nome, apelido, campo)], entidade, ordem)."""
    ent = ENT_PADRAO
    if ents is None:
        return [(f, p, n, a, c) for f, p, n, a, c in D.COLS_BRASIL], ent, D.ORDEM_BRASIL
    if ent not in ents:
        alt = [n for n in ents if "brasil" in norm(n)]
        if not alt:
            sys.exit(f"A tabela '{ent}' nao existe mais no BI. Tabelas: {sorted(ents)}")
        ent = alt[0]
        print(f"AVISO: tabela '{ENT_PADRAO}' nao encontrada; usando '{ent}'.", flush=True)
    props = ents[ent]
    cols, usadas = [], set()
    for campo in CSV_COLS:
        if campo == "pop_2022":
            if "pop_2022" in ents.get("IBGE", []):
                cols.append(("i", "pop_2022", "Sum(IBGE.pop_2022)", APELIDO[campo], campo))
            else:
                print("AVISO: IBGE.pop_2022 nao existe mais; segue sem populacao (o painel nao usa).", flush=True)
            continue
        p = achar(props, campo)
        if p is None:
            print(f"AVISO: nenhuma coluna de '{campo}' na tabela '{ent}'. Segue sem ela; no csv fica vazia.", flush=True)
            continue
        usadas.add(p)
        cols.append(("o", p, f"{ent}.{p}", APELIDO[campo], campo))
        print(f"  {campo:12} <- {p}", flush=True)
    novas = [p for p in props if p not in usadas]
    if novas:
        print(f"Colunas da tabela '{ent}' que o painel nao usa (inclui as novas): {novas}", flush=True)
    faltam = ESSENCIAIS - {c[4] for c in cols}
    if faltam:
        sys.exit(f"Colunas essenciais sem correspondente no BI: {sorted(faltam)}. Colunas atuais de '{ent}': {props}. Nada foi gravado.")
    campos = {c[4]: c[1] for c in cols}
    if "data_licenc" in campos:
        ordem = [{"Direction": 2, "Expression": {"Column": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": campos["data_licenc"]}}}]
    else:
        alvo = campos.get("id") or campos.get("fistel") or campos["ibge"]
        ordem = [{"Direction": 1, "Expression": {"Column": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": alvo}}}]
        print(f"AVISO: sem coluna de data de funcionamento; ordenando por '{alvo}'.", flush=True)
    return cols, ent, ordem


def de_para(cols, ent):
    return [{"Name": "o", "Entity": ent, "Type": 0}] + ([{"Name": "i", "Entity": "IBGE", "Type": 0}] if any(c[0] == "i" for c in cols) else [])


def select_de(cols):
    return [dict(D._ref(f, p), Name=n, NativeReferenceName=a) for f, p, n, a, _ in cols]


def total_bi(ent, idprop):
    if not idprop:
        return None
    try:
        sel = [{"Aggregation": {"Expression": D._ref("o", idprop), "Function": 5},
                "Name": f"Min({ent}.{idprop})", "NativeReferenceName": "Contagem"}]
        return int(D.escalares(D.X.ler_resposta(D.pedir(D.corpo([{"Name": "o", "Entity": ent, "Type": 0}], sel)), None))[0])
    except Exception as e:
        print("AVISO: nao consegui o total de linhas do BI:", str(e)[:200], flush=True)
        return None


def baixar(cols, ent, ordem):
    """Baixa; se o BI recusar uma coluna que nao existe mais, tira so ela e tenta de novo (ate 6 vezes)."""
    for _ in range(6):
        try:
            return cols, D.paginar(de_para(cols, ent), select_de(cols), ordem)
        except RuntimeError as e:
            m = re.search(r"Column reference '([^']+)'", str(e))
            if "CouldNotResolve" not in str(e) or not m:
                raise
            ref = m.group(1).encode().decode("unicode_escape")
            sai = [c for c in cols if c[1] == ref or norm(c[1]) == norm(ref) or norm(ref).endswith(norm(c[1]))]
            if not sai:
                raise
            if any(c[4] in ESSENCIAIS for c in sai):
                sys.exit(f"O BI recusou a coluna essencial '{ref}'. Nada foi gravado.")
            print(f"O BI recusou a coluna '{ref}'; tirando {[c[4] for c in sai]} e tentando de novo.", flush=True)
            cols = [c for c in cols if c not in sai]
    sys.exit("Muitas colunas recusadas pelo BI. Nada foi gravado.")


def main():
    os.makedirs("data", exist_ok=True)
    ents = esquema()
    if ents:
        relatar_esquema(ents, ENT_PADRAO)
    cols, ent, ordem = planejar(ents)
    idprop = next((c[1] for c in cols if c[4] == "id"), None)
    total = total_bi(ent, idprop)
    if total:
        print(f"O BI informa {total} linhas na tabela '{ent}'.", flush=True)
    cols, linhas = baixar(cols, ent, ordem)

    idx = {c[4]: i for i, c in enumerate(cols)}
    chave = "id" if "id" in idx else ("fistel" if "fistel" in idx else None)
    if not chave:
        sys.exit("Nem #_id nem Fistel vieram do BI; nao da para identificar as estacoes. Nada foi gravado.")
    unicos = len({l[idx[chave]] for l in linhas})
    print(f"Baixadas {len(linhas)} linhas, {unicos} chaves unicas ({chave}).", flush=True)
    if unicos < MIN_LINHAS or (total and unicos < total * 0.99):
        sys.exit(f"Poucas linhas ({unicos} unicas; BI informa {total}; minimo {MIN_LINHAS}). Nada foi gravado.")

    tmp = DESTINO + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLS)
        for l in linhas:
            linha = []
            for nome in CSV_COLS:
                src = nome if nome in idx else ("fistel" if nome == "id" and "fistel" in idx else None)   # sem #_id, usa o Fistel
                if src is None:
                    linha.append("")
                    continue
                v = l[idx[src]]
                linha.append("" if v is None else (D.para_data(v) if nome in D.COLUNAS_DATA else v))
            w.writerow(linha)
    os.replace(tmp, DESTINO)
    faltam = [n for n in CSV_COLS if n not in idx]
    print(f"OK: {DESTINO}" + (f" (campos sem coluna no BI: {faltam})" if faltam else ""), flush=True)

    try:
        ctx = {}
        D.passo_data_bi([], ctx)
        if ctx.get("data_bi", "")[:4].isdigit():
            open("data/data_bi.txt", "w").write(ctx["data_bi"])
            print("Data de atualizacao do BI:", ctx["data_bi"])
    except Exception as e:
        print("Sem data de atualizacao do BI (usando a data da execucao):", str(e)[:150])


if __name__ == "__main__":
    main()
