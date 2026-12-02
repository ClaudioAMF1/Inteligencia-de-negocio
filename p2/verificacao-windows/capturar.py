"""Abre a P2 no Power BI Desktop e fotografa a janela do relatório em cada página."""
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

import psutil
import win32api
import win32con
import win32gui
import win32process
from PIL import ImageGrab, ImageStat
from playwright.sync_api import sync_playwright
from pywinauto import Desktop, keyboard

resultados = Path(os.environ["P2_RESULTADOS"])
resultados.mkdir(parents=True, exist_ok=True)
paginas = [
    ("A", "A · Ativações", "Ativações de cartões de crédito por ano"),
    ("C", "C · Cartões ativos", "Participação de cada produto nos cartões de crédito ativos"),
    ("I", "I · Gasto médio", "Gasto médio por transação e por tipo de compra"),
    ("K", "K · Evolução das compras", "Quantidade mensal de compras presenciais e não presenciais"),
]


def simples(texto):
    return "".join(c for c in unicodedata.normalize("NFKD", str(texto)).casefold() if not unicodedata.combining(c)).strip()


def melhorar_tela():
    try:
        atual = win32api.EnumDisplaySettings(None, win32con.ENUM_CURRENT_SETTINGS)
        modos = []
        for i in range(350):
            try:
                modo = win32api.EnumDisplaySettings(None, i)
            except Exception:
                break
            if 1440 <= modo.PelsWidth <= 1920 and 900 <= modo.PelsHeight <= 1200 and modo.BitsPerPel == atual.BitsPerPel:
                modos.append(modo)
        if modos and atual.PelsWidth < 1600:
            escolha = min(modos, key=lambda m: abs(m.PelsWidth-1600)+abs(m.PelsHeight-900))
            win32api.ChangeDisplaySettings(escolha, 0)
    except Exception as err:
        print("Resolução mantida:", err, flush=True)


def janelas():
    lista = []
    def coletar(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if psutil.Process(pid).name().lower() == "pbidesktop.exe":
                lista.append((hwnd, win32gui.GetWindowText(hwnd)))
        except (psutil.Error, OSError):
            pass
    win32gui.EnumWindows(coletar, None)
    return lista


def principal():
    dados = []
    for hwnd, titulo in janelas():
        if not titulo:
            continue
        x, y, xx, yy = win32gui.GetWindowRect(hwnd)
        if xx-x > 350 and yy-y > 230:
            dados.append(((xx-x)*(yy-y), hwnd))
    return max(dados)[1] if dados else None


def focar(hwnd):
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        Desktop(backend="uia").window(handle=hwnd).set_focus()


def foto(nome, hwnd=None):
    tela = ImageGrab.grab()
    if hwnd:
        x, y, xx, yy = win32gui.GetWindowRect(hwnd)
        box = (max(x, 0), max(y, 0), min(xx, tela.width), min(yy, tela.height))
        if box[2] > box[0] and box[3] > box[1]:
            tela = tela.crop(box)
    tela.save(resultados / (nome + ".png"))
    return max(ImageStat.Stat(tela.convert("RGB")).stddev) > 8


def controles(hwnd):
    try:
        root = Desktop(backend="uia").window(handle=hwnd)
        return root.descendants()
    except Exception:
        return []


def rotulo(el):
    try:
        return el.element_info.name or ""
    except Exception:
        return ""


def ativar(el):
    try:
        el.select()
    except Exception:
        try:
            el.invoke()
        except Exception:
            el.click_input()


def botoes_iniciais():
    nomes = {"skip for now","ignorar por enquanto","not now","agora nao","maybe later","talvez mais tarde","continuar sem entrar","continue without signing in","got it","entendi","load","carregar","open report","abrir relatorio"}
    for hwnd, titulo in janelas():
        for c in controles(hwnd):
            try:
                if c.element_info.control_type in ("Button","Hyperlink") and simples(rotulo(c)) in nomes and c.is_visible() and c.is_enabled():
                    ativar(c)
                    print("Abertura do relatório:", rotulo(c), flush=True)
                    time.sleep(1)
                    return
            except Exception:
                continue


def ligar_browser(pw):
    try:
        return pw.chromium.connect_over_cdp("http://127.0.0.1:9222", timeout=2200)
    except Exception:
        return None


def frames(browser):
    try:
        return [f for ctx in browser.contexts for page in ctx.pages for f in page.frames] if browser else []
    except Exception:
        return []


def visivel_texto(frame, texto):
    try:
        loc = frame.get_by_text(texto, exact=True)
        for i in range(min(loc.count(), 15)):
            el = loc.nth(i)
            if el.is_visible():
                return el
    except Exception:
        pass
    return None


def localizar_aba(browser, hwnd, nome):
    for frame in frames(browser):
        el = visivel_texto(frame, nome)
        if el:
            try:
                el.click(timeout=2500)
                return True
            except Exception:
                pass
    cand = [c for c in controles(hwnd) if simples(rotulo(c)) == simples(nome)]
    for c in cand:
        try:
            if c.is_visible():
                ativar(c)
                return True
        except Exception:
            pass
    return False


def ler_textos(browser, hwnd):
    areas = []
    for frame in frames(browser):
        try:
            txt = frame.locator("body").inner_text(timeout=1400)
            if txt:
                areas.append(txt)
        except Exception:
            pass
    if not areas or not any("miranda agrobank" in simples(txt) for txt in areas):
        areas.append("\n".join(rotulo(c) for c in controles(hwnd) if rotulo(c)))
    return "\n".join(areas)


def diagnostico(browser, hwnd):
    try:
        titulos = [(t, win32gui.GetClassName(h)) for h,t in janelas()]
        c = [(v.element_info.control_type,rotulo(v)[:190]) for v in controles(hwnd) if rotulo(v)][:450] if hwnd else []
        paginas_web = []
        for f in frames(browser):
            try:
                paginas_web.append({"titulo": f.page.title(),"texto": f.locator("body").inner_text(timeout=1500)[:9000]})
            except Exception:
                pass
        (resultados/"diagnostico.json").write_text(json.dumps({"janelas":titulos,"controles":c,"conteudo_do_relatorio":paginas_web},ensure_ascii=False,indent=2),encoding="utf-8")
        print("Janelas do Power BI:", titulos, " | Controles:", c[:24], flush=True)
        foto("diagnostico", hwnd)
    except Exception as err:
        print("Diagnóstico:", err, flush=True)


def salvar_pbix(hwnd):
    focar(hwnd)
    keyboard.send_keys("^+s",pause=.1)
    arquivo = str(resultados / "P2_INE_Claudio_2321070.pbix")
    for _ in range(12):
        time.sleep(1)
        for h,titulo in janelas():
            cl = win32gui.GetClassName(h)
            if cl == "#32770" and any(x in simples(titulo) for x in ("save","salvar","guardar")):
                janela = Desktop(backend="win32").window(handle=h)
                edit = janela.child_window(class_name="Edit",found_index=0)
                edit.set_edit_text(arquivo)
                edit.set_focus()
                keyboard.send_keys("{ENTER}")
                for _ in range(24):
                    if Path(arquivo).exists() and Path(arquivo).stat().st_size > 100000:
                        print("PBIX salvo pelo Power BI Desktop.", flush=True)
                        return
                    time.sleep(1)
                return
        for c in controles(hwnd):
            try:
                if simples(rotulo(c)) in ("browse","procurar","browse this device","procurar neste dispositivo","procurar este dispositivo") and c.is_visible():
                    ativar(c)
                    break
            except Exception:
                pass
    print("O comando Salvar como não abriu a caixa de arquivo.", flush=True)


def main():
    exe, arquivo = sys.argv[1:]
    melhorar_tela()
    env = os.environ.copy()
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = "--remote-debugging-port=9222 --remote-debugging-address=127.0.0.1 --force-renderer-accessibility"
    subprocess.Popen([exe, arquivo], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with sync_playwright() as pw:
        browser = None
        hwnd = None
        try:
            aberto = False
            for tentativa in range(65):
                if not browser:
                    browser = ligar_browser(pw)
                hwnd = principal()
                if hwnd:
                    if tentativa in (5,15,35):
                        diagnostico(browser, hwnd)
                    if tentativa % 3 == 0:
                        botoes_iniciais()
                    if localizar_aba(browser, hwnd, paginas[0][1]) or paginas[0][2] in ler_textos(browser, hwnd):
                        aberto = True
                        break
                time.sleep(2)
            if not aberto:
                raise RuntimeError("A primeira página do relatório não ficou disponível.")
            focar(hwnd)
            time.sleep(2)
            for letra, aba, titulo in paginas:
                if not localizar_aba(browser, hwnd, aba) and letra != "A":
                    raise RuntimeError("A aba não foi localizada: " + aba)
                pronto = False
                for _ in range(18):
                    time.sleep(1)
                    lido = ler_textos(browser, hwnd)
                    if simples(titulo) not in simples(lido):
                        continue
                    erros = ("couldn't load the data", "something's wrong with one or more fields","erro ao buscar dados","nao foi possivel carregar os dados", "error fetching data","can't display this visual","nao e possivel exibir este visual")
                    if any(msg in simples(lido) for msg in erros):
                        raise RuntimeError("O Power BI encontrou um erro no visual da questão " + letra)
                    pronto = True
                    break
                if not pronto:
                    raise RuntimeError("O título do visual não apareceu: " + titulo)
                time.sleep(3)
                win32api.SetCursorPos((4,4))
                if not foto(letra, hwnd):
                    raise RuntimeError("Captura da janela vazia em " + aba)
                print("Página capturada diretamente no Desktop:", aba, flush=True)
            try:
                salvar_pbix(hwnd)
            except Exception as err:
                print("Salvar PBIX:",err,flush=True)
        finally:
            diagnostico(browser, hwnd)


if __name__ == "__main__":
    main()
