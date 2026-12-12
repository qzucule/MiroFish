"""Ponto de entrada: ``mirofish`` / ``python -m mirofish``.

Comandos:
  serve  (por omissão) — abre a aplicação no browser
  run    — executa o pipeline completo sem interface e grava o relatório
  demo   — corre o pipeline com o motor de demonstração e o exemplo incluído
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

from . import APP_NAME, __version__


def _free_port(preferred: int, host: str) -> int:
    for port in [preferred] + list(range(preferred + 1, preferred + 30)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host if host != "0.0.0.0" else "127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


_LOG = None


def _diagnostics(home: Path) -> None:
    """Regista erros fatais e excepções de fios em <dados>/erros.log (para diagnóstico)."""
    global _LOG
    import faulthandler
    import traceback

    try:
        _LOG = open(home / "erros.log", "a", encoding="utf-8", buffering=1)
        _LOG.write(f"\n=== {APP_NAME} {__version__} — arranque {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        faulthandler.enable(_LOG, all_threads=True)
    except OSError:
        return
    default = threading.excepthook

    def hook(a):
        try:
            _LOG.write(f"[{time.strftime('%H:%M:%S')}] excepção no fio {getattr(a.thread, 'name', '?')}:\n")
            traceback.print_exception(a.exc_type, a.exc_value, a.exc_traceback, file=_LOG)
        except Exception:  # noqa: BLE001
            pass
        default(a)

    threading.excepthook = hook


def serve(args: argparse.Namespace) -> None:
    from .core import Core
    from .server import create_app

    core = Core(Path(args.home) if args.home else None)
    _diagnostics(core.home)
    app = create_app(core)
    port = _free_port(args.port, args.host)
    url = f"http://127.0.0.1:{port}/"
    print(f"\n  {APP_NAME} v{__version__}")
    print(f"  Dados: {core.home}")
    print(f"  Aberto em: {url}")
    print("  (feche esta janela ou prima Ctrl+C para terminar)\n")
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    try:
        from waitress import serve as wserve

        wserve(app, host=args.host, port=port, threads=16, channel_timeout=600, ident=APP_NAME)
    except ImportError:
        app.run(host=args.host, port=port, threaded=True, use_reloader=False)


def _wait(core, job_id: str, label: str) -> dict:
    last = ""
    while True:
        j = core.jobs.get(job_id)
        msg = f"  [{label}] {j['progress']:5.1f}% {j['message']}"
        if msg != last:
            print(msg, flush=True)
            last = msg
        if j["status"] in ("done", "error", "cancelled", "interrupted"):
            if j["status"] != "done":
                raise SystemExit(f"Falhou: {label}: {j.get('error') or j['status']}")
            return j
        time.sleep(0.5)


def run_pipeline(args: argparse.Namespace, demo: bool = False) -> None:
    from .core import Core
    from .services import environment, graph, projects, report, simulation

    core = Core(Path(args.home) if args.home else None)
    if demo:
        core.settings.update({"provider": "demo"})
        from .config import static_dir

        sample = static_dir() / "examples" / "cenario-exemplo.md"
        files = [(sample.name, sample.read_bytes())]
        requirement = args.requirement or (
            "Como vão reagir os assinantes, a concorrência, o regulador e a imprensa ao aumento de 18% no preço do pacote "
            "básico da SatVision Moçambique nas próximas duas semanas, e que medidas podem reduzir a perda de clientes?"
        )
        rounds = args.rounds or 8
    else:
        if not args.file:
            raise SystemExit("Indique pelo menos um ficheiro com --file")
        files = [(Path(f).name, Path(f).read_bytes()) for f in args.file]
        requirement = args.requirement or ""
        if not requirement:
            raise SystemExit("Indique a pergunta de previsão com --requirement")
        rounds = args.rounds or core.settings.get("max_rounds")
    pid = projects.create_project(core, args.name or "Projecto CLI", requirement, files)
    print(f"Projecto {pid}")
    _wait(core, core.jobs.start("graph", pid, graph.build_graph, core, pid), "grafo")
    sid = environment.create_simulation(core, pid, {"max_rounds": rounds, "max_agents": args.agents or core.settings.get("max_agents")})
    _wait(core, core.jobs.start("prepare", sid, environment.prepare_simulation, core, sid), "ambiente")
    _wait(core, simulation.start_simulation(core, sid), "simulação")
    rep = report.start_report(core, sid)
    _wait(core, rep["job_id"], "relatório")
    r = report.get_report(core, report_id=rep["report_id"])
    out_dir = Path(args.out or (core.home / "exports"))
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"relatorio-{sid}.md"
    html_path = out_dir / f"relatorio-{sid}.html"
    md_path.write_text(r["markdown"], encoding="utf-8")
    html_path.write_text(report.report_html(r), encoding="utf-8")
    print(f"\nRelatório: {md_path}\n           {html_path}")


def main(argv=None) -> None:
    try:  # pilha maior para os fios (no Windows a pilha por omissão é pequena)
        threading.stack_size(16 * 1024 * 1024)
    except (ValueError, RuntimeError):
        pass
    if sys.platform == "win32":
        os.environ.setdefault("PYTHONIOENCODING", "utf-8")
        for stream in (sys.stdout, sys.stderr):
            if stream and hasattr(stream, "reconfigure"):
                try:
                    stream.reconfigure(encoding="utf-8", errors="replace")
                except Exception:
                    pass
    parser = argparse.ArgumentParser(prog="mirofish", description=f"{APP_NAME} — motor de inteligência de enxame")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    parser.add_argument("--home", help="Pasta de dados (por omissão ~/MiroFishStandalone ou MIROFISH_HOME)")
    sub = parser.add_subparsers(dest="cmd")

    p_serve = sub.add_parser("serve", help="Abre a aplicação (por omissão)")
    p_serve.add_argument("--port", type=int, default=int(os.environ.get("MIROFISH_PORT", 5001)))
    p_serve.add_argument("--host", default=os.environ.get("MIROFISH_HOST", "127.0.0.1"))
    p_serve.add_argument("--no-browser", action="store_true")

    for name in ("run", "demo"):
        p = sub.add_parser(name, help="Pipeline completo sem interface" if name == "run" else "Demonstração offline")
        p.add_argument("--file", action="append", help="Documento-semente (repetível)")
        p.add_argument("--requirement", help="Pergunta de previsão")
        p.add_argument("--name")
        p.add_argument("--rounds", type=int)
        p.add_argument("--agents", type=int)
        p.add_argument("--out", help="Pasta de saída do relatório")

    args = parser.parse_args(argv)
    if args.cmd in (None, "serve"):
        if args.cmd is None:
            args.port = int(os.environ.get("MIROFISH_PORT", 5001))
            args.host = os.environ.get("MIROFISH_HOST", "127.0.0.1")
            args.no_browser = bool(os.environ.get("MIROFISH_NO_BROWSER"))
        serve(args)
    elif args.cmd == "run":
        run_pipeline(args)
    elif args.cmd == "demo":
        run_pipeline(args, demo=True)


if __name__ == "__main__":
    main()
