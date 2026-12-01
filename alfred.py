"""Alfred no terminal. Para a interface web, use: python web.py"""
import aprovacao
import brain
import config
import conversas
import internet
import menu
import tools


def _alerta(texto: str) -> None:
    print(f"\n\n[LEMBRETE] {texto}\nVocê: ", end="", flush=True)


def _pedir_permissao(d: dict) -> None:
    print(f"\n\n[PERMISSÃO] O Alfred quer acessar o site: {d['host']}\n  endereço: {d['url']}")
    for aviso in d["avisos"]:
        print(f"  atenção: {aviso}")
    while True:
        r = input("  [s] permitir sempre | [u] só desta vez | [n] negar | [b] negar e bloquear: ").strip().lower()
        decisao = {"s": "sempre", "u": "uma_vez", "n": "negar", "b": "bloquear"}.get(r)
        if decisao:
            internet.decidir(d["id"], decisao)
            break
    print("Alfred: ", end="", flush=True)


def _pedir_aprovacao(d: dict) -> None:
    print(f"\n\n[APROVAÇÃO] {d['titulo']}\n" + "-" * 50 + f"\n{d['detalhe']}\n" + "-" * 50)
    while True:
        r = input("  Executar? [s] sim | [n] não: ").strip().lower()
        if r in ("s", "n"):
            aprovacao.decidir(d["id"], r == "s")
            break
    print("Alfred: ", end="", flush=True)


def main():
    historico = brain.carregar_memoria()
    tools.iniciar_vigia(_alerta)
    print(f"Alfred online ({config.MODELO_LEVE}" + (f" + {config.MODELO_PESADO}" if config.MODELO_PESADO else "") + "). Digite /menu para escolher uma ação ou /ajuda para ver os comandos.\n")

    while True:
        try:
            entrada = input("Você: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nAté logo, Caetano.")
            break

        if not entrada:
            continue
        if entrada in ("/menu", "/"):
            item = menu.abrir()
            if not item:
                continue
            entrada = item["cmd"]
            if item["arg"]:
                extra = input(f"  {entrada}").strip()
                if not extra:
                    continue
                entrada += extra
            print(f"Você: {entrada}")
        if entrada == "/sair":
            print("Até logo, Caetano.")
            break
        if entrada == "/limpar":
            historico.clear()
            conversas.limpar_atual()
            print("Memória limpa.")
            continue
        if entrada.startswith("/") and entrada.split()[0] not in ("/equipe", "/fluxo", "/trocar-so", "/importar"):
            resultado = brain.atalho(entrada)
            historico = brain.carregar_memoria()  # /nova e /abrir-conversa trocam a conversa em uso
            print(resultado if resultado is not None else "Comando desconhecido. /ajuda")
            continue

        print("Alfred: ", end="", flush=True)
        try:
            for tipo, dado in brain.turno(historico, entrada):
                if tipo == "texto":
                    print(dado, end="", flush=True)
                elif tipo == "ferramenta":
                    print(f"\n  [ferramenta: {dado}]\nAlfred: ", end="", flush=True)
                elif tipo == "fontes":
                    print(f"\n  [biblioteca: {', '.join(dado)}]\nAlfred: ", end="", flush=True)
                elif tipo == "permissao":
                    _pedir_permissao(dado)
                elif tipo == "site" and not dado["ok"]:
                    print(f"\n  [site bloqueado: {dado['host']} - {dado['motivo']}]\nAlfred: ", end="", flush=True)
                elif tipo == "aprovacao":
                    _pedir_aprovacao(dado)
                elif tipo == "agente":
                    print(f"\n[{dado['nome']}]\n", end="", flush=True)
                elif tipo == "plano":
                    print(f"\n{dado['titulo']}:")
                    for i, p in enumerate(dado["passos"], 1):
                        print(f"  {i}. {p['nome']} - {p['tarefa'][:90]}")
                elif tipo == "modelo":
                    print(f"\n  (modelo: {dado['nome']}{' - pesado' if dado['pesado'] else ''}{' - ' + dado['provedor'] if dado.get('provedor') else ''})", end="", flush=True)
                elif tipo == "status":
                    print(f"\n  ({dado})", end="", flush=True)
                elif tipo == "aviso":
                    print(f"\n[aviso] {dado}\nAlfred: ", end="", flush=True)
            print()
        except Exception as e:
            print(
                f"\n[erro] Não consegui falar com o Ollama: {e}\n"
                "Confira se ele está rodando (ollama serve) e se o modelo foi baixado."
            )


if __name__ == "__main__":
    main()
