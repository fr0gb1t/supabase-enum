#!/usr/bin/env python3
# =============================================================================
# supabase_enum.py — PostgREST schema & column enumeration
# =============================================================================
# Uso:
#   python3 supabase_enum.py <url> <key> [opciones]
#
# Ejemplos:
#   python3 supabase_enum.py https://abc.supabase.co sb_publishable_xxx
#   python3 supabase_enum.py https://abc.supabase.co sb_publishable_xxx -w wordlists/tables_business.txt
#   python3 supabase_enum.py https://abc.supabase.co sb_publishable_xxx --columnas
#   python3 supabase_enum.py https://abc.supabase.co sb_publishable_xxx --columnas -wc wordlists/columns_common.txt
# =============================================================================

import sys
import re
import json
import time
import argparse
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    import requests
except ImportError:
    print("[!] Falta 'requests'. Instala con: pip3 install requests")
    sys.exit(1)

class C:
    RED    = '\033[0;31m'
    GREEN  = '\033[0;32m'
    YELLOW = '\033[1;33m'
    BLUE   = '\033[0;34m'
    CYAN   = '\033[0;36m'
    BOLD   = '\033[1m'
    NC     = '\033[0m'

def c(color, text):
    return f"{color}{text}{C.NC}"

def redact_url(url):
    """Redacta URL: ofusca subdomain, muestra dominio + path"""
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        host = parsed.netloc
        path = parsed.path

        # Ofusca el subdomain (ej: abc.supabase.co -> ***.supabase.co)
        parts = host.split(".")
        if len(parts) > 2:
            parts[0] = "***"
        obfuscated_host = ".".join(parts)

        return f"https://{obfuscated_host}{path}"
    except:
        return "https://***[obfuscated]"

def redact_key(key):
    """Redacta key: muestra solo primeros 10 y últimos 5 chars"""
    if len(key) <= 15:
        return key[:5] + "*" * (len(key) - 5)
    return key[:10] + "*" * (len(key) - 15) + key[-5:]

def filename_only(path):
    """Extrae solo el nombre del archivo del path"""
    return os.path.basename(path)

def normalize_base(url):
    url = url.rstrip("/")
    if url.endswith("/rest/v1"):
        return url
    return f"{url}/rest/v1"

def load_wordlist(path):
    if not os.path.exists(path):
        print(c(C.RED, f"[!] Wordlist no encontrada: {path}"))
        sys.exit(1)
    with open(path) as f:
        words = [
            line.strip()
            for line in f
            if line.strip() and not line.startswith("#")
        ]
    return words

def make_headers(key):
    return {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Accept": "application/json",
    }

def req_get(session, url, headers, timeout=10):
    try:
        r = session.get(url, headers=headers, timeout=timeout)
        return r.status_code, r.text
    except requests.exceptions.RequestException as e:
        return None, str(e)

def req_post(session, url, headers, payload, timeout=10):
    try:
        h = {**headers, "Content-Type": "application/json", "Prefer": "return=representation"}
        r = session.post(url, headers=h, data=payload, timeout=timeout)
        return r.status_code, r.text
    except requests.exceptions.RequestException as e:
        return None, str(e)

def banner(base, wl_tablas, wl_cols, n_tablas, n_cols, threads, rate, key=None):
    print(c(C.CYAN + C.BOLD, """
  +------------------------------------------+
  |        supabase_enum.py                  |
  |   PostgREST schema enumeration tool      |
  +------------------------------------------+"""))
    print(f"\n  {c(C.BOLD, 'Target:')}          {redact_url(base)}")
    if key:
        print(f"  {c(C.BOLD, 'API Key:')}         {redact_key(key)}")
    print(f"  {c(C.BOLD, 'Wordlist tablas:')} {filename_only(wl_tablas)} ({n_tablas} palabras)")
    if wl_cols:
        print(f"  {c(C.BOLD, 'Wordlist cols:')}  {filename_only(wl_cols)} ({n_cols} palabras)")
    print(f"  {c(C.BOLD, 'Threads:')}         {threads}")
    print(f"  {c(C.BOLD, 'Rate:')}            {rate} req/s\n")

def fingerprint(session, base, headers):
    print(c(C.BLUE, "[*] Verificando target..."))
    status, body = req_get(session, f"{base}/nonexistent_xyz_abc_123", headers)

    if status is None:
        print(c(C.RED, f"[!] No se pudo conectar: {body}"))
        sys.exit(1)

    if "Invalid API key" in body:
        print(c(C.RED, "[!] API key invalida o revocada"))
        sys.exit(1)

    if "PGRST" in body:
        print(c(C.GREEN, "[+] PostgREST confirmado"))
    else:
        print(c(C.YELLOW, f"[?] No se detecto PostgREST. Respuesta: {body[:100]}"))
        ans = input("    Continuar de todas formas? [s/N] ").strip().lower()
        if ans != "s":
            sys.exit(0)
    print()

def fase_hints(session, base, headers, wordlist, threads, rate):
    print(c(C.BLUE, "[*] Fase 1 - Error-based enumeration (buscando hints)"))
    print("    PostgREST sugiere tablas reales cuando pedis una inexistente similar\n")

    discovered = {}
    lock       = threading.Lock()
    delay      = 1.0 / rate if rate > 0 else 0
    done_count = [0]

    def probe(word):
        time.sleep(delay)
        status, body = req_get(session, f"{base}/{word}", headers)
        hints_found = []
        if status == 404 and body:
            matches = re.findall(r"public\.(\w+)", body)
            for m in matches:
                if m != word:
                    hints_found.append((m, word))
        return hints_found

    with ThreadPoolExecutor(max_workers=threads) as ex:
        futures = {ex.submit(probe, w): w for w in wordlist}
        for future in as_completed(futures):
            results = future.result()
            with lock:
                done_count[0] += 1
                for tabla, via in results:
                    if tabla not in discovered:
                        discovered[tabla] = via
                        print(f"\r    {c(C.YELLOW, '->')} {c(C.BOLD, tabla)} {c(C.BLUE, '(via hint de ' + repr(via) + ')')}          ")
                print(f"\r    Progreso: {done_count[0]}/{len(wordlist)}", end="", flush=True)

    print(f"\r    Progreso: {len(wordlist)}/{len(wordlist)} - completado      ")
    print()

    if discovered:
        print(c(C.GREEN, f"[+] {len(discovered)} tabla(s) descubiertas via hints"))
    else:
        print(c(C.YELLOW, "[-] No se encontraron hints. Proba con una wordlist mas amplia."))
    print()
    return discovered

def fase_acceso_directo(session, base, headers, wordlist, threads, rate):
    print(c(C.BLUE, "[*] Fase 2 - Tablas accesibles sin autenticacion (RLS ausente)"))
    print("    [!] DATOS = sin RLS, datos reales expuestos")
    print("    [~] []    = ambiguo: vacia O RLS silenciando (no distinguible sin auth)\n")

    accesibles = {}
    lock       = threading.Lock()
    delay      = 1.0 / rate if rate > 0 else 0
    done_count = [0]

    def probe(word):
        time.sleep(delay)
        status, body = req_get(session, f"{base}/{word}", headers)
        if status == 200 and body is not None:
            stripped = body.strip()
            if stripped.startswith("["):
                tiene_datos = stripped != "[]" and len(stripped) > 2
                return word, "DATOS" if tiene_datos else "VACIA"
        return word, None

    with ThreadPoolExecutor(max_workers=threads) as ex:
        futures = {ex.submit(probe, w): w for w in wordlist}
        for future in as_completed(futures):
            tabla, estado = future.result()
            with lock:
                done_count[0] += 1
                if estado is not None:
                    accesibles[tabla] = estado
                    if estado == "DATOS":
                        print(f"\r    {c(C.RED, '[!]')} {c(C.BOLD, tabla)} {c(C.RED, '-> ACCESIBLE CON DATOS - sin RLS')}          ")
                    else:
                        print(f"\r    {c(C.YELLOW, '[~]')} {tabla} {c(C.YELLOW, '-> responde [] (vacia o RLS silenciando)')}          ")
                print(f"\r    Progreso: {done_count[0]}/{len(wordlist)}", end="", flush=True)

    print(f"\r    Progreso: {len(wordlist)}/{len(wordlist)} - completado      ")
    print()

    con_datos = {t for t, e in accesibles.items() if e == "DATOS"}
    ambiguas  = {t for t, e in accesibles.items() if e == "VACIA"}

    if con_datos:
        print(c(C.RED, f"[!] {len(con_datos)} tabla(s) con datos expuestos sin auth"))
    if ambiguas:
        print(c(C.YELLOW, f"[~] {len(ambiguas)} tabla(s) con respuesta ambigua ([])"))
    if not accesibles:
        print(c(C.GREEN, "[+] Ninguna tabla expone datos directamente"))
    print()
    return accesibles

def fase_consulta_detallada(session, base, headers, tablas):
    if not tablas:
        return

    print(c(C.BLUE, "[*] Fase 3 - Consulta detallada de tablas encontradas\n"))

    for tabla in sorted(tablas):
        print(f"  {c(C.BOLD, '-> ' + tabla)}")
        status, body = req_get(session, f"{base}/{tabla}?limit=3&order=id.desc", headers)

        if body is None:
            print(f"    {c(C.RED, 'Error de conexion')}\n")
            continue

        try:
            data = json.loads(body)
            if isinstance(data, list) and len(data) > 0:
                print(c(C.RED, "    [!] DATOS EXPUESTOS:"))
                formatted = json.dumps(data, indent=2, ensure_ascii=False)
                for line in formatted[:800].split("\n"):
                    print(f"    {line}")
            elif isinstance(data, list):
                print(c(C.YELLOW, "    Responde [] - vacia o RLS silenciando (no distinguible sin auth)"))
            elif isinstance(data, dict):
                code = data.get("code", "")
                if code == "PGRST301" or "permission denied" in body.lower():
                    print(c(C.GREEN, "    RLS activo - acceso denegado explicito"))
                else:
                    print(f"    {body[:120]}")
        except json.JSONDecodeError:
            print(f"    Respuesta no JSON: {body[:120]}")
        print()

def fase_columnas(session, base, headers, tablas, col_wordlist, threads, rate):
    """
    Descubre columnas via INSERT error-based:
      PGRST204 -> columna no existe  -> ignorar
      42501    -> RLS bloqueo        -> columna existe
      23xxx    -> constraint         -> columna existe
      201      -> INSERT exitoso     -> columna existe + sin RLS escritura (critico)
    """
    if not tablas or not col_wordlist:
        return {}

    print(c(C.BLUE, "[*] Fase extra - Enumeracion de columnas via error-based INSERT"))
    print("    Manda INSERTs con cada nombre de columna y lee el error\n")

    resultados = {}
    lock        = threading.Lock()
    delay       = 1.0 / rate if rate > 0 else 0

    def probe_col(tabla, col):
        time.sleep(delay)
        payload = json.dumps({col: "supabase_enum_test"})
        status, body = req_post(session, f"{base}/{tabla}", headers, payload)

        if body is None:
            return tabla, col, None
        if "Could not find" in body and "column" in body:
            return tabla, col, None
        if "42501" in body or "row-level security" in body:
            return tabla, col, "RLS"
        try:
            code = json.loads(body).get("code", "")
            if code.startswith("23"):
                return tabla, col, "CONSTRAINT"
        except Exception:
            pass
        if status == 201:
            return tabla, col, "INSERT_OK"
        return tabla, col, None

    for tabla in sorted(tablas):
        print(f"  {c(C.BOLD, '-> ' + tabla)}")
        resultados[tabla] = {}
        done_count = [0]

        with ThreadPoolExecutor(max_workers=threads) as ex:
            futures = {ex.submit(probe_col, tabla, col): col for col in col_wordlist}
            for future in as_completed(futures):
                t, col, resultado = future.result()
                with lock:
                    done_count[0] += 1
                    if resultado is not None:
                        resultados[tabla][col] = resultado
                        if resultado == "INSERT_OK":
                            print(f"\r    {c(C.RED, '[!]')} {col} {c(C.RED, '-> INSERT exitoso - sin RLS en escritura!')}          ")
                        elif resultado == "CONSTRAINT":
                            print(f"\r    {c(C.YELLOW, '->')} {col} {c(C.YELLOW, '(existe, constraint)')}          ")
                        else:
                            print(f"\r    {c(C.YELLOW, '->')} {col} {c(C.GREEN, '(existe)')}          ")
                    print(f"\r    Progreso: {done_count[0]}/{len(col_wordlist)}", end="", flush=True)

        print(f"\r    Progreso: {len(col_wordlist)}/{len(col_wordlist)} - completado      ")

        cols = list(resultados[tabla].keys())
        if cols:
            print(c(C.GREEN, f"    {len(cols)} columna(s) encontradas: {', '.join(sorted(cols))}"))
        else:
            print(c(C.YELLOW, "    Sin columnas encontradas con esta wordlist"))
        print()

    return resultados

def resumen(hints, accesibles, columnas):
    print(c(C.BOLD, "=========================================="))
    print(c(C.BOLD, "  RESUMEN"))
    print(c(C.BOLD, "==========================================\n"))

    # Tablas
    print(c(C.BOLD, "  TABLAS DESCUBIERTAS"))
    todas = set(hints.keys()) | set(accesibles.keys())
    if todas:
        for tabla in sorted(todas):
            partes = []
            if tabla in hints:
                partes.append(f"hint via '{hints[tabla]}'")
            if tabla in accesibles:
                e = accesibles[tabla]
                if e == "DATOS":
                    partes.append(c(C.RED, "datos expuestos"))
                else:
                    partes.append(c(C.YELLOW, "responde []"))
            print(f"    {c(C.BOLD, tabla)} - {', '.join(partes)}")
    else:
        print(f"    {c(C.YELLOW, 'Ninguna tabla descubierta')}")
    print()

    # RLS
    print(c(C.BOLD, "  ESTADO DE RLS"))
    con_datos = {t for t, e in accesibles.items() if e == "DATOS"}
    ambiguas  = {t for t, e in accesibles.items() if e == "VACIA"}

    if con_datos:
        print(f"    {c(C.RED, '[!] Sin RLS - datos expuestos:')}")
        for t in sorted(con_datos):
            print(f"        {c(C.RED, t)}")
        print()
        print("    Fix:")
        print("      ALTER TABLE <tabla> ENABLE ROW LEVEL SECURITY;")
        print('      CREATE POLICY "no anon" ON <tabla> FOR SELECT USING (false);')
    else:
        print(f"    {c(C.GREEN, '[+] Sin tablas con datos expuestos directamente')}")

    if ambiguas:
        print(f"\n    {c(C.YELLOW, '[~] Responden [] (ambiguo - vacia o RLS silenciando):')}")
        for t in sorted(ambiguas):
            print(f"        {t}")
    print()

    # Columnas
    if columnas:
        print(c(C.BOLD, "  COLUMNAS DESCUBIERTAS"))
        for tabla in sorted(columnas.keys()):
            cols = columnas[tabla]
            print()
            if cols:
                print(f"    {c(C.BOLD, tabla)}")
                for col in sorted(cols.keys()):
                    tipo = cols[col]
                    if tipo == "INSERT_OK":
                        indicador = c(C.RED, "sin RLS en escritura")
                    elif tipo == "CONSTRAINT":
                        indicador = c(C.YELLOW, "existe (constraint)")
                    else:
                        indicador = c(C.GREEN, "existe")
                    print(f"        {col:<25} {indicador}")
            else:
                print(f"    {tabla} - sin columnas encontradas")
        print()

    print(c(C.BOLD, "==========================================\n"))

def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))

    parser = argparse.ArgumentParser(
        description="PostgREST schema & column enumeration para Supabase",
        formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("url",  help="URL del proyecto: https://abc.supabase.co o .../rest/v1")
    parser.add_argument("key",  help="Anon key: sb_publishable_xxx o eyJxxx")
    parser.add_argument("-w",  "--wordlist",
        default=os.path.join(script_dir, "wordlists/tables_common.txt"),
        help="Wordlist de tablas (default: wordlists/tables_common.txt)")
    parser.add_argument("-wc", "--wordlist-cols",
        default=os.path.join(script_dir, "wordlists/columns_common.txt"),
        help="Wordlist de columnas (default: wordlists/columns_common.txt)")
    parser.add_argument("-t",  "--threads",   type=int,   default=10,  help="Threads (default: 10)")
    parser.add_argument("-r",  "--rate",      type=float, default=10,  help="Req/s (default: 10)")
    parser.add_argument("--columnas",   action="store_true", help="Activar enumeracion de columnas")
    parser.add_argument("--no-detalle", action="store_true", help="Saltar fase 3")

    args = parser.parse_args()

    base      = normalize_base(args.url)
    headers   = make_headers(args.key)
    wl_tablas = load_wordlist(args.wordlist)
    wl_cols   = load_wordlist(args.wordlist_cols) if args.columnas else []

    banner(base, args.wordlist, args.wordlist_cols if args.columnas else None,
           len(wl_tablas), len(wl_cols), args.threads, args.rate, args.key)

    session = requests.Session()
    session.headers.update({"User-Agent": "supabase-enum/2.0"})

    fingerprint(session, base, headers)

    hints      = fase_hints(session, base, headers, wl_tablas, args.threads, args.rate)
    todas      = sorted(set(wl_tablas) | set(hints.keys()))
    accesibles = fase_acceso_directo(session, base, headers, todas, args.threads, args.rate)

    if not args.no_detalle:
        fase_consulta_detallada(session, base, headers, set(hints.keys()) | set(accesibles.keys()))

    columnas = {}
    if args.columnas:
        tablas_para_cols = sorted(set(hints.keys()) | set(accesibles.keys()))
        columnas = fase_columnas(session, base, headers, tablas_para_cols, wl_cols, args.threads, args.rate)

    resumen(hints, accesibles, columnas)

if __name__ == "__main__":
    main()
