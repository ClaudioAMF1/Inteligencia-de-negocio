"""Confere as medidas no Analysis Services iniciado pelo próprio Power BI Desktop."""
import json
import os
import time
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import psutil
import win32com.client


def portas_do_modelo():
    portas = set()
    raiz = Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "Power BI Desktop" / "AnalysisServicesWorkspaces"
    for arquivo in raiz.glob("*/Data/msmdsrv.port.txt"):
        raw = arquivo.read_bytes()
        texto = raw.replace(b"\x00", b"").decode("ascii", "ignore").strip()
        if texto.isdecimal():
            portas.add(int(texto))
    for processo in psutil.process_iter(["name"]):
        if (processo.info["name"] or "").lower() != "msmdsrv.exe":
            continue
        try:
            portas.update(c.laddr.port for c in processo.net_connections(kind="tcp") if c.status == psutil.CONN_LISTEN)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return sorted(portas)


def consultar(conexao, dax):
    registros, _ = conexao.Execute(dax)
    linhas = []
    while not registros.EOF:
        linhas.append([registros.Fields.Item(i).Value for i in range(registros.Fields.Count)])
        registros.MoveNext()
    registros.Close()
    return linhas


def abrir():
    ultimo = "Aguardando a abertura do modelo."
    for _ in range(36):
        for porta in portas_do_modelo():
            try:
                servidor = "Provider=MSOLAP;Data Source=localhost:" + str(porta) + ";"
                geral = win32com.client.Dispatch("ADODB.Connection")
                geral.ConnectionTimeout = 4
                geral.Open(servidor)
                catalogos = consultar(geral, "SELECT [CATALOG_NAME] FROM $SYSTEM.DBSCHEMA_CATALOGS")
                geral.Close()
                for (catalogo,) in catalogos:
                    conn = win32com.client.Dispatch("ADODB.Connection")
                    conn.ConnectionTimeout = 4
                    conn.CommandTimeout = 30
                    conn.Open(servidor + "Initial Catalog=" + str(catalogo) + ";")
                    teste = consultar(conn, 'EVALUATE ROW("Total", COUNTROWS(Transacoes))')
                    if int(teste[0][0]) == 139568:
                        print("Base transacional carregada no motor local do Power BI Desktop.", flush=True)
                        return conn
                    conn.Close()
            except Exception as erro:
                ultimo = str(erro)
        time.sleep(3)
    raise RuntimeError("Não foi possível consultar o modelo carregado. " + ultimo[:700])


def centavos(v):
    return str(Decimal(str(v)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def conferir():
    conn = abrir()
    try:
        a = consultar(conn, 'EVALUATE SUMMARIZECOLUMNS(Cartoes[Ano_Ativacao], "Quantidade", [Ativações de crédito])')
        a = {int(ano): int(n) for ano, n in a if ano is not None and n is not None}
        assert a == {2020: 445, 2021: 934, 2022: 905, 2023: 640, 2024: 26}, a

        c = consultar(conn, 'EVALUATE SUMMARIZECOLUMNS(Cartoes[Produto_Mastercard], "Ativos", [Cartões de crédito ativos], "Participação", [Participação nos ativos de crédito])')
        c = {produto: [int(n), centavos(float(taxa) * 100)] for produto, n, taxa in c if n is not None}
        assert c == {"Platinum": [1119, "37.93"], "Black": [830, "28.14"], "Gold": [691, "23.42"], "Standard": [310, "10.51"]}, c

        i = consultar(conn, 'EVALUATE SUMMARIZECOLUMNS(Transacoes[Tipo_Compra], "Todos", [Todos (R$)], "Positivos", [Compras positivas (R$)], "Compras", [Nº de compras])')
        i = {tipo: [centavos(media), centavos(positivos), int(n)] for tipo, media, positivos, n in i}
        assert i == {"CP": ["612.64", "614.05", 97689], "CNP": ["613.38", "614.48", 41727]}, i

        linhas = consultar(conn, 'EVALUATE SUMMARIZECOLUMNS(Transacoes[AnoMes], "CP", [CP · presencial], "CNP", [CNP · não presencial]) ORDER BY Transacoes[AnoMes]')
        assert len(linhas) == 24, len(linhas)
        k = {}
        for mes, cp, cnp in linhas:
            ano = int(mes) // 100
            soma = k.setdefault(ano, [0, 0])
            soma[0] += int(cp)
            soma[1] += int(cnp)
        assert k == {2023: [55336, 23805], 2024: [42353, 17922]}, k
        saida = {"A": a, "C": c, "I": i, "K": k, "K_mensal": linhas}
        destino = Path(os.environ["P2_RESULTADOS"]) / "conferencia-dax.json"
        destino.write_text(json.dumps(saida, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print("Medidas das questões A, C, I e K conferidas no modelo em execução.", flush=True)
    finally:
        conn.Close()


if __name__ == "__main__":
    conferir()
