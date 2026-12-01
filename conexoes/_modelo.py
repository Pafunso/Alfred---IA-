"""MOLDE de conexão (ignorado pelo carregador porque o nome começa com '_').

Para criar uma conexão: copie este arquivo para conexoes/<nome>.py, ajuste e salve. O Alfred percebe sozinho
(sem reiniciar). Veja o resultado em /menu > Conexões ou no comando /conexoes.

Regras:
  - Sem dependências externas obrigatórias: se precisar de uma biblioteca, importe DENTRO das funções.
  - Segredos (tokens) vêm de variáveis de ambiente ou do config.py, nunca escritos no arquivo.
  - Erro neste arquivo nunca derruba o Alfred: a conexão só aparece com o estado "erro" e a mensagem.
  - Ferramentas que ALTERAM algo (enviar, apagar, criar, pagar) devem ter requer_aprovacao=True: o Alfred mostra o
    cartão com os argumentos e só executa se você aprovar. Se o campo faltar, o padrão é pedir aprovação.
  - Texto escrito por terceiros (issues, e-mails, páginas) deve voltar embrulhado com conexoes.conteudo_externo(origem, texto).
  - Depois que texto da internet entra na conversa, as ferramentas de conexões ficam bloqueadas naquela pergunta.
"""
import os

# --- 1. Identificação (obrigatório) ---
nome = "exemplo"                                   # minúsculas, números e _ ; vira o prefixo das ferramentas
descricao = "Molde de conexão (leitura livre e escrita com aprovação)"


# --- 2. Estado (obrigatório): rápida e sem efeitos colaterais ---
def ativo() -> bool:
    """Conexão só fica ativa se estiver configurada (aqui: token em variável de ambiente)."""
    return bool(os.environ.get("ALFRED_EXEMPLO_TOKEN"))


# --- 3. Ferramentas ---
def _ler_itens(limite: int = 5) -> str:
    """Leitura: roda direto, sem aprovação. Devolva sempre texto curto."""
    # token = os.environ["ALFRED_EXEMPLO_TOKEN"]
    # ... chamar o serviço aqui ...
    return f"(exemplo) {limite} itens"


def _criar_item(titulo: str, texto: str = "") -> str:
    """Escrita: só roda depois que você aprova no cartão."""
    # ... chamar o serviço aqui ...
    return f"(exemplo) item criado: {titulo}"


def ferramentas() -> list:
    """Lista das ferramentas expostas. No Alfred elas aparecem como '<nome>_<ferramenta>' (ex.: exemplo_listar)."""
    return [
        {
            "nome": "listar",                                     # vira exemplo_listar
            "descricao": "Lista os itens mais recentes (somente leitura).",
            "funcao": _ler_itens,
            "parametros": {"limite": {"type": "integer", "description": "Quantos itens mostrar (padrão 5)"}},
            "obrigatorios": [],
            "requer_aprovacao": False,                            # leitura livre
        },
        {
            "nome": "criar",                                      # vira exemplo_criar
            "descricao": "Cria um item novo no serviço.",
            "funcao": _criar_item,
            "parametros": {"titulo": {"type": "string", "description": "Título do item"},
                           "texto": {"type": "string", "description": "Texto opcional"}},
            "obrigatorios": ["titulo"],
            "requer_aprovacao": True,                             # escrita: passa pelo cartão de aprovação
            "titulo_aprovacao": "Criar item no serviço exemplo",  # opcional: título do cartão
            "resumo_aprovacao": lambda a: f"Vai criar: {a.get('titulo', '')}",  # opcional: linha extra no cartão
        },
    ]
