# Alfred v2.0

Assistente pessoal local, rodando com Ollama. Sem custo, sem nuvem e sem dependências Python obrigatórias.
A internet é opcional e fica sob o seu controle: o Alfred só abre os sites que você autorizar.

## Instalação

1. Instale o Ollama: https://ollama.com/download
2. Baixe o modelo leve: `ollama pull llama3.2:3b`. Opcional, para engenharia: `ollama pull qwen2.5:7b` (sem ele, o Alfred usa só o leve)
3. (Opcional) `pip install psutil pypdf` — psutil para CPU/bateria/processos, pypdf para ler PDFs
4. Estrutura de pastas (a `static/` é obrigatória para a interface web):

```
alfred/
├── alfred.py     # versão terminal
├── web.py        # interface web
├── brain.py      # conversa, memória e atalhos
├── tools.py      # ferramentas
├── biblioteca.py # biblioteca de documentos
├── internet.py   # internet limitada e proteções
├── agentes.py    # carrega e escolhe os especialistas
├── execucao.py   # executor de Python com travas
├── aprovacao.py  # cartões de aprovação
├── conversas.py  # conversas salvas (pasta conversas/)
├── turnos.py     # perguntas em segundo plano e eventos SSE
├── agentes/      # um .md por especialista, em pastas por departamento
├── config.py     # configurações
└── static/
    └── index.html
```

## Como rodar

| Comando | O que faz |
|---|---|
| `python web.py` | interface web no PC (abre o navegador sozinho) |
| `python web.py --rede` | também acessível pelo celular, na mesma rede Wi-Fi |
| `python alfred.py` | versão terminal |

Na primeira execução, o Alfred cria o arquivo `token.txt` (a senha de acesso) e mostra um link já com a senha. No celular, abra o link do "No celular" que aparece no terminal; ele guarda a senha e não pede de novo.

## Biblioteca (aba na interface)

A aba **Biblioteca** é onde o Alfred estuda. Envie arquivos (toque ou arraste; vários de uma vez) ou cole um texto, e ele passa a consultar tudo isso nas conversas, **sem internet**.

- **Formatos:** PDF, Word (.docx), PowerPoint (.pptx), EPUB, HTML, TXT, Markdown, CSV, JSON e código. PDFs escaneados (só imagem) não têm texto para ler.
- **Como ele usa:** a cada pergunta, o Alfred procura os trechos mais relevantes (busca local por palavras, entende acentos e plural), coloca no contexto e mostra embaixo da resposta de quais documentos veio (linha "Fontes").
- **Resumir um documento inteiro:** peça "resuma o documento X"; ele lê o arquivo em partes.
- **Terminal:** `/biblioteca` lista os documentos e `/aprender <arquivo>` adiciona um (só dentro de `PASTAS_PERMITIDAS`).
- Tudo fica na pasta `biblioteca/` (originais + índice). Para apagar um documento, use o botão Remover na aba.
- Limites em `config.py`: `MAX_UPLOAD_MB`, `BIB_TRECHOS_CONTEXTO`, `BIB_MAX_CHARS_CONTEXTO`.
- Com um modelo pequeno (3B), perguntas que dependem de vários documentos ao mesmo tempo podem sair incompletas; um modelo maior melhora isso.

## Internet limitada

Por padrão o Alfred não acessa nenhum site. Quando você pede algo como "leia https://pt.wikipedia.org/wiki/Platao", ele **pergunta na conversa** se pode abrir aquele site:

- **Permitir sempre**: o site fica na lista de permitidos (aba **Internet**), e você pode revogar quando quiser.
- **Só desta vez**: vale até o fim daquela pergunta.
- **Negar** ou **Negar e bloquear**: o site nunca mais é aberto nem perguntado.

Se você não responder em 2 minutos, o pedido é negado. A decisão só vale se vier da interface; o modelo não consegue se autorizar. Na aba **Internet** você também liga e desliga tudo, libera sites manualmente, vê o histórico e desbloqueia. No terminal: `/internet`, `/permitir <site>`, `/bloquear <site>` e `/internet on|off`.

**Proteções, na ordem em que acontecem:**

1. **Nome do site**: só `https` e porta padrão; recusa endereço IP, `localhost`, nomes internos, usuário/senha na URL, nomes com caracteres especiais (`xn--`) e imitações de marcas conhecidas (`paypa1.com`, `login-nubank.com`, `g00gle.com`).
2. **Reputação**: antes de perguntar a você, consulta o Quad9 (9.9.9.9), um DNS que bloqueia domínios de malware e phishing. Site marcado como perigoso é bloqueado sem nem pedir sua permissão. Opcional: chave gratuita do Google Safe Browsing em `SAFE_BROWSING_KEY`.
3. **Rede**: o endereço é resolvido uma única vez e a conexão usa exatamente esse IP. Se o nome apontar para a sua rede interna, roteador ou o próprio computador, é bloqueado (ataque do tipo SSRF / DNS rebinding). O certificado do site é conferido.
4. **Download**: só lê páginas de texto, no máximo 2 MB, com prazo total de 25 s. Executáveis, PDFs, imagens e arquivos "disfarçados" de página são recusados. Sem cookies, sem JavaScript, sem enviar nada seu. Redirecionamentos para outro site pedem nova permissão.
5. **Conteúdo**: a página é analisada e bloqueada se pedir senha ou cartão, tiver script ofuscado ou elementos invisíveis, ou trouxer **instruções escondidas para a IA** (a técnica de "prompt injection": texto invisível mandando o assistente abrir apps, vazar dados ou ignorar regras).
6. **Contenção**: o texto da internet chega ao modelo marcado como não confiável, e **depois de ler uma página, todas as outras ferramentas (abrir apps, arquivos, notas, biblioteca) ficam bloqueadas até o fim daquela pergunta**. Assim, mesmo que uma página engane o modelo, ela não consegue fazer nada no seu computador.

Tudo fica registrado em `internet_log.jsonl` (sem os parâmetros das URLs) e na aba Internet.

**Limites e privacidade:**
- A consulta de reputação envia o **nome do site** ao Quad9 (como qualquer DNS faria). Com o Safe Browsing ligado, a URL completa vai ao Google.
- Se a rede não deixar consultar o Quad9, o Alfred segue sem essa camada e registra o aviso. Para exigir a verificação, use `WEB_REPUTACAO_OBRIGATORIA = True` em `config.py`.
- Nenhuma defesa é perfeita: um site novo e ainda desconhecido, de aparência legítima, pode passar pela reputação. Autorize só sites que você conhece.
- Páginas que dependem de JavaScript podem vir incompletas, e páginas que falam sobre prompt injection podem ser bloqueadas por engano.
- Limite de 3 sites por pergunta (`WEB_MAX_POR_PERGUNTA`) e URLs com parâmetros curtos, para dificultar o envio de dados para fora.

## O que ele faz

**Conversa**: em português, com memória em `memoria.json`. Tudo que você colocar em `conhecimento/` (`.txt`/`.md`) ele lê a cada mensagem.

**Ferramentas** (peça em linguagem natural, use os botões da interface ou digite o atalho):

| Atalho | Função |
|---|---|
| `/buscar <nome>` | acha arquivos pelo nome |
| `/texto <termo>` | busca dentro do conteúdo dos arquivos |
| `/varrer [pasta]` | tamanho total, tipos e maiores arquivos |
| `/duplicados [pasta]` | acha duplicados (só relata) |
| `/sistema` | SO, CPU, RAM, disco, bateria |
| `/processos` | o que mais consome memória |
| `/abrir <app>` | abre app da lista em `config.py` |
| `/lembrete <min> <texto>` | lembrete (aviso na tela e notificação do navegador) |
| `/nota <texto>` | anotação em `notas.md` |
| `/biblioteca` · `/aprender <arquivo>` | lista / adiciona documentos à biblioteca |
| `/internet` · `/permitir <site>` · `/bloquear <site>` | gerencia os sites da internet limitada |

Na interface web, o botão de parar interrompe a resposta no meio.

## Tempo real (SSE) e aprovação por botões

A resposta chega por **Server-Sent Events**: o navegador inicia a pergunta (`POST /api/chat`) e acompanha por `GET /api/eventos`.
Como a pergunta roda em segundo plano no servidor, **fechar a aba, recarregar ou trocar de rede não a interrompe**: a tela reconecta sozinha e continua de onde parou (cabeçalho `Last-Event-ID`), inclusive com um pedido de aprovação ainda aberto. Para parar de verdade, use o botão de parar (ele cancela no servidor e nega pedidos pendentes).

**Faixa de atividade** (acima do campo de texto), atualizada ao vivo:
Agente em ação e passo da equipe ("Passo 2 de 3"), ferramenta em uso, **etapas da internet por site** (analisando o endereço, consultando a reputação, baixando a página, verificando o conteúdo), modelo em uso (leve ou pesado), tempo decorrido e "Aguardando sua decisão". O título da aba ganha um "(!)" enquanto algo espera você.

**Cartões de decisão**: executar código Python (você vê o código) e liberar um site (permitir sempre, só desta vez, negar, negar e bloquear). O servidor controla o tempo e o resultado: se você decidir de outro aparelho, a tela original atualiza na hora; sem resposta no prazo, o pedido é negado e o cartão mostra "tempo esgotado".
Detalhes técnicos: o token continua no cabeçalho `Authorization` (nunca na URL), os eventos ficam guardados por 15 minutos e há quadros de manutenção a cada 10 s para redes de celular.

## Conexões (pasta conexoes/)

Para integrar um serviço no futuro, crie um arquivo `conexoes/<nome>.py` (copie `conexoes/_modelo.py`). Ele aparece sozinho, sem reiniciar, em `/menu` > Conexões e em `/conexoes [nome]`. Nenhum serviço vem implementado.

- Contrato: `nome`, `descricao`, `ativo()` (rápida, sem efeitos) e `ferramentas()` (lista de dicts com `nome`, `descricao`, `funcao`, `parametros`, `obrigatorios`, `requer_aprovacao`).
- As ferramentas viram `<conexao>_<ferramenta>`. Com `requer_aprovacao=True` (também o padrão se o campo faltar) o cartão de aprovação aparece antes de rodar; leitura livre usa `False`.
- Arquivos iniciados por `_` são ignorados. Erro de import, de contrato ou de configuração só marca a conexão como "erro"; o Alfred nunca deixa de iniciar.
- Como as demais ferramentas fora do núcleo, ficam bloqueadas depois que texto da internet entra na conversa. Nunca sobrescrevem ferramentas do núcleo.
- Texto escrito por terceiros deve voltar com `conexoes.conteudo_externo(origem, texto)`: o Alfred reconhece a marca e bloqueia as ferramentas fora do núcleo seguro naquela pergunta.
- Primeira conexão real: `conexoes/github.py` (repositórios e issues). Fica ativa só com a variável `ALFRED_GITHUB_TOKEN`; fala apenas com api.github.com; listar/ler é livre, criar issue e comentar passam pelo cartão de aprovação; o token nunca é mostrado.
- Testes: `python -m unittest test_conexoes test_github`.

## Provedores de IA (provedores.py)

O Ollama local continua sendo o padrão. Para usar Claude, GPT ou Gemini, defina a chave numa variável de ambiente e reinicie o Alfred: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` ou `GEMINI_API_KEY`. Depois: `/provedor` (lista), `/provedor claude [modelo]`, `/provedor openai`, `/provedor gemini`, `/provedor ollama`, ou o grupo Provedor no `/menu`. API: `GET` e `POST /api/provedores` (`{"provedor": "claude", "modelo": "..."}`).

- Agentes, ferramentas, aprovações, conteúdo externo e os módulos `[x]` valem para qualquer provedor: o `brain.py` monta o mesmo prompt e `provedores.py` traduz mensagens, `tool_calls` e resultados para cada API (stdlib, sem SDKs).
- Modelos padrão por papel (leve e pesado) em `config.py` (`MODELOS_NUVEM`); confira se a sua conta tem acesso a eles. `/provedor claude <modelo>` fixa um modelo para os dois papéis.
- A escolha fica em `provedor.json` (só nome e modelo). As chaves nunca são gravadas, nem aparecem na API, em URLs, em erros, em conversas ou em resultados de ferramentas (qualquer ocorrência vira `[chave removida]`); vão só em cabeçalhos HTTPS, sem seguir redirecionamentos.
- Se a chave do provedor escolhido sumir, o Alfred avisa e usa o Ollama local, e volta sozinho quando a chave voltar.
- Privacidade: com um provedor de nuvem ativo, mensagens, trechos da biblioteca, módulos `[x]` e saídas de ferramentas são enviados à empresa. O cabeçalho mostra `[nuvem]` e o `/provedor` repete o aviso. Só você troca de provedor: o modelo não tem ferramenta para isso.

## Frontend em arquivos (static/)

`static/index.html` guarda só a marcação; o resto foi separado, sem mudar o visual nem os textos:
- `base.css`: estilos estruturais. `retro.css`: camada retrô monocromática, verde fósforo (departamento design ou `data-phosphor="green"`), olho (CSS) e paleta `/menu`. Carrega depois de `base.css`.
- `olho.js`: olho em canvas (carrega primeiro). `app.js`: SSE, conversa, `/menu`, módulos, conexões, aprovações e notificações.
- O `web.py` serve `/static/<arquivo>` só para `.css` e `.js` (`text/css` e `application/javascript`), sem token (o navegador não envia cabeçalho em `<link>`/`<script>`; só o Host é checado), recusando `..`, caminhos codificados, barra invertida, links para fora e qualquer outra extensão. A CSP agora é `script-src 'self'; style-src 'self'`, sem `unsafe-inline`: não escreva script ou estilo embutido no HTML.
- `<meta name="theme-color">` acompanha o tema: `#050505` no monocromático e `#070c05` no fósforo. O `app.js` lê o `--bg` do `body` a cada mudança de `data-agent-dept` ou `data-phosphor`, então um novo departamento só precisa do seletor no CSS.

## Módulos / projetos salvos (pasta modulos/)

Guarde ferramentas, skills e repositórios que você já baixou (nada é clonado automaticamente) em `modulos/<nome>/`. Os marcados `[x]` têm o manual entregue ao modelo em uso (leve, pesado e agentes), como apoio para construir outros projetos.

- Cada pasta é um módulo. Com `manifesto.json` (`nome`, `descricao`, `tipo` = `ferramenta` | `skill` | `claude`, `comando_base`, `guia_arquivo`, `ativo`, `saida_confiavel`). Sem manifesto, o Alfred usa `CLAUDE.md`, `SKILL.md` ou `README.md` (nessa ordem) como manual e detecta o tipo: `claude` (`CLAUDE.md`), `skill` (`SKILL.md`), `ferramenta` (`package.json`, `requirements.txt`, `*.py` ou `*.sh`) ou `hibrido` (guia claude/skill junto com arquivos de ferramenta, ou `CLAUDE.md` e `SKILL.md` juntos). Pastas com `_` ou `.` no início são ignoradas; copie `modulos/_modelo` para começar.
- Tags: `[CLAUDE]`, `[CLI]` (ferramenta), `[SKILL]` e `[HIBRIDO]`. A sua escolha `[x]` / `[ ]` fica em `modulos_estado.json` e vale mais que o campo `ativo` do manifesto.
- Interface: aba MÓDULOS, categoria Módulos no `/menu` (terminal e paleta web), e os comandos `/modulos` e `/modulo <nome> [on|off]`. API: `GET /api/modulos` e `POST /api/modulos/<nome>/toggle`.
- `executar_modulo(nome, args)` roda o `comando_base` do módulo ativo na pasta dele, sem shell, com ambiente mínimo (sem tokens), limite de tempo e de saída, **sempre depois do cartão de aprovação**. A saída de módulos sem `saida_confiavel: true` é marcada como texto de terceiros.
- `/importar <url-github>` baixa um repositório público (`https://github.com/<dono>/<repo>`, nada além disso) para `modulos/<repo>/`: mostra um cartão de aprovação com dono, repo e pasta de destino, baixa o zip de `codeload.github.com` só com a biblioteca padrão (sem `git`), recusa caminhos suspeitos do zip (Zip Slip), ignora links simbólicos e respeita os limites `MODULOS_IMPORT_*` do `config.py` (download, tamanho descompactado, número de arquivos, tempo). Nunca sobrescreve uma pasta existente, e o módulo entra desativado: leia o manual antes de ativar. Também há o campo Importar na aba MÓDULOS e o item "Importar do GitHub" no `/menu`. O modelo não consegue chamar a importação sozinho.
- Já integrados: `browser-use` (agente de navegador, com `comando_base` do CLI), `servers` (servidores MCP de referência) e `langfuse` (só a documentação, o repositório inteiro passa dos limites de importação). Cada um tem um `GUIA-ALFRED.md` curto como manual.
- Os manuais são texto de terceiros: entram no prompt com a ressalva de que não substituem as suas ordens. Limites em `config.py`: `MODULOS_TEMPO`, `MODULOS_SAIDA_MAX`, `MODULOS_GUIA_MAX`, `MODULOS_CONTEXTO_MAX`.

## Menu de ações (/menu)

Conversa livre é o padrão: qualquer texto que não comece com `/` ou `@` vai direto ao chat. O `/menu` é opcional.

- Terminal: `/menu` (ou `/`) abre uma lista agrupada (Conversa, Sistema, Agentes, Status) com setas, Enter, Esc e filtro digitando. Sem terminal interativo, vira lista numerada. Itens que precisam de complemento (`@agente`, `/equipe`) pedem o texto em seguida.
- Web: digite `/` no campo vazio, `/menu` ou toque no botão `/` ao lado do campo. Filtro rápido, setas, Enter e Esc; toque escolhe. Se o filtro não achar nada, Enter envia o texto como comando normal.
- O catálogo é único (`menu.py`) e a web o recebe em `/api/menu`.
- `/trocar-so [destino]` roda a ferramenta dentro do turno, então o cartão de aprovação aparece na web e no terminal.
- Testes: `python -m unittest test_menu test_trocar_so`.

## Dual boot: trocar_so

Ferramenta `trocar_so(destino)`: detecta o sistema com `platform.system()` e reinicia direto no outro (Linux <-> Windows), sempre depois de você aprovar no cartão (que mostra os comandos exatos). A aprovação aparece como cartão na web e como pergunta [s]/[n] no terminal; sem nenhum dos dois, é negada.

- Linux -> Windows: `efibootmgr --bootnext ID` (UEFI) ou `grub-reboot "Título"` (exige `GRUB_DEFAULT=saved`), depois `systemctl reboot`. Sem root, usa `sudo -n`; libere esses comandos no sudoers.
- Windows -> Linux: `bcdedit /set {fwbootmgr} bootsequence {GUID} /addfirst` e `shutdown /r /t 0`, em terminal de administrador.
- Identificadores: `BOOT_WINDOWS_ID` (Linux) e `BOOT_LINUX_ID` (Windows) no `config.py` ou em `ALFRED_BOOT_WINDOWS_ID` / `ALFRED_BOOT_LINUX_ID`; `ALFRED_BOOT_METODO` = auto, efibootmgr ou grub. Sem configuração, a ferramenta explica como descobrir.
- Testes: `python -m unittest test_trocar_so`.

## Interface retrô

Toda a interface usa uma camada CSS única ("camada retro", no fim do `<style>` do `static/index.html`): terminal monocromático, fonte mono, cantos retos, abas invertidas, cartões com `>` e faixa ao vivo com cursor. A variante verde fósforo cobre a página inteira só enquanto um agente do departamento design está ativo (`body[data-agent-dept="design"]`) e volta ao monocromático ao terminar.

## Olho retrô (canvas)

Na tela inicial o Alfred mostra um olho em canvas que pisca devagar. Ao enviar um pedido ou comando, as pálpebras fecham (cerca de 0,5 s) antes de a conversa aparecer; depois o olho reabre em formato compacto, ao lado do cabeçalho e das linhas ">" com departamento, agente e estado em tempo real.

- Repouso e demais departamentos: olho pontilhado monocromático em fundo escuro.
- Departamento mapeado (hoje `design`): verde fósforo em ASCII, moldura CRT, barra invertida e linhas de varredura.
- O `body` recebe `data-agent-dept` e `data-agent-name` durante a resposta; ao terminar ou em "Nova conversa", voltam ao repouso.
- Mapear outro departamento: acrescente um seletor `body[data-agent-dept="x"] #olho` com `--olho-*` e `--olho-modo` (pontos ou ascii) no CSS; o JS não muda.
- Respeita "reduzir movimento" (sem piscada e sem espera).

## Avisos no navegador e no celular

Quando uma aprovação ou permissão de site fica pendente e a aba está oculta, o Alfred mostra uma notificação local via Service Worker (rota `/sw.js`).

- Ative pelo botão "Ativar avisos" no cabeçalho; a permissão só é pedida nesse clique.
- Sem permissão, continua o "(!)" no título da aba.
- Cada pedido gera no máximo um aviso (tag `alfred-<id>`), mesmo ao reatar o SSE ou recarregar.
- O aviso fecha sozinho quando o pedido é aprovado, negado, cancelado ou expira em qualquer aparelho, e ao voltar para a aba.
- O aviso nunca traz o código; revise e decida no cartão (tocar no aviso abre o cartão).
- Limites: só funciona em https ou localhost; é notificação local (a aba precisa estar aberta, e o celular pode suspender abas em segundo plano). Push com a aba fechada exigiria um servidor de push.

## Modelos leve e pesado, e economia de tokens

**Dois modelos, escolhidos sozinhos** (`config.py`):

| Papel | Padrão | Usado em |
|---|---|---|
| Leve (triagem) | `MODELO_LEVE` = `llama3.2:3b` | conversa geral, planejar a equipe, resumos e agentes comuns |
| Pesado | `MODELO_PESADO` = `qwen2.5:7b` | agentes dos `DEPARTAMENTOS_PESADOS` (engenharia) e o modo Codar |

A triagem é gratuita: o roteador por palavras-chave escolhe o especialista sem gastar tokens, e quem planeja a equipe é o modelo leve. Só quando um agente de engenharia vai trabalhar o modelo pesado é carregado, com janela maior (`NUM_CTX_PESADO`) e `KEEP_ALIVE_PESADO` curto, para devolver a memória logo.
Uma ficha de agente pode escolher o próprio modelo: `modelo: leve`, `modelo: pesado` ou o nome de um modelo do Ollama (ex.: `modelo: qwen2.5-coder:7b`).

**Reserva automática**: se o modelo pesado não estiver instalado, ou não couber na memória, o Alfred avisa ("use `ollama pull ...`") e segue com o leve; o modelo com problema fica de fora por `INDISPONIVEL_SEGUNDOS`. Modelos que recusam ferramentas passam a responder só com texto. `MODELOS_RESERVA` aceita outros modelos leves para tentar se o leve falhar. `MODELO_PESADO = None` desliga o pesado. `/modelos` mostra a situação, e a interface mostra qual modelo respondeu.

**Compressão automática do histórico** (`conversas.py`): o histórico completo continua salvo e visível, mas o modelo recebe só um resumo do começo da conversa mais as mensagens recentes. Quando o trecho não resumido passa de `CONTEXTO_LIMITE_TOKENS`, o modelo leve condensa o começo (`MANTER_RECENTES` mensagens nunca são resumidas). Se o resumo pelo modelo falhar, entra um resumo simples sem modelo, então nunca trava. Há também um teto duro (`CONTEXTO_ORCAMENTO_TOKENS`) para o histórico enviado. Os tokens são estimados (cerca de 3 caracteres por token, para mais).

## Modos e conversas salvas (aba Conversa)

**Modo** (botão no alto da conversa, como o seletor de modelo): diz ao Alfred o que você quer fazer agora.
Geral, Codar, Design, Estudar, Planejar, Conteúdo e Meu PC. Dentro de um modo o Alfred recebe uma instrução de foco
e, na escolha automática, procura o especialista só nos departamentos daquele modo (por exemplo, Codar usa engenharia e testes).
Para criar ou ajustar modos, edite `MODOS` em `config.py`. No terminal: `/modo` e `/modo codigo`.

**Histórico**: cada conversa é salva sozinha em `conversas/`, com título (da primeira pergunta), modo e mensagens.
O botão **Conversas** abre a lista: **Retomar** continua de onde parou, **Deixar para depois** marca o trabalho que você vai
retomar (filtro "Para depois"), **Renomear** e **Apagar**. **Nova** começa outra sem perder a atual.
Trocar de conversa só é possível com o Alfred parado. No terminal: `/conversas`, `/nova`, `/abrir-conversa <n>`.
A memória antiga (`memoria.json`) é importada como "Conversa anterior" na primeira execução.

## Agentes (a equipe do Alfred)

O Alfred coordena especialistas organizados por departamento, no mesmo formato da pasta `.claude/agents` que você mostrou:

```
agentes/
├── engenharia/  produto/  marketing/  design/  gestao-projetos/
├── operacoes/  testes/  estudos/  pessoal/
│   ├── _departamento.md        # nome e descrição do departamento
│   └── <especialista>.md       # um arquivo por agente
└── _fluxos/                    # receitas com vários agentes em sequência
```

São 9 departamentos, 44 especialistas e 5 fluxos (novo projeto, revisar projeto, estudar material, manutenção do PC, ideia para design).

**Como chamar**

| Você escreve | O que acontece |
|---|---|
| `@desenvolvedor-frontend crie uma tela de login` | esse especialista responde |
| `/equipe criar um app de notas` | o Alfred monta o plano (1 a 4 especialistas), eles trabalham em sequência (cada um recebe o resultado do anterior) e o Alfred resume |
| `/fluxo novo-projeto app de metas` | roda uma receita pronta |
| um pedido normal | com a escolha automática ligada, o Alfred chama o especialista quando o pedido combina claramente; em dúvida ou empate, responde ele mesmo |

Também: `/agentes`, `/fluxos`, `/agente ligar|desligar <id>`, `/agentes auto on|off`, `/workspace`. Na aba **Agentes** você vê tudo, busca, liga/desliga, cria novos especialistas, roda fluxos e abre, baixa ou apaga o que eles produziram.

**Como é um agente** (compatível com o estilo Claude Code: `name`, `description` e `tools` também funcionam):

```
---
nome: Mentor de SQL
descricao: Explica e revisa consultas SQL.
palavras: sql, consulta, join, indice
ferramentas: ler_arquivo, escrever_arquivo
---
Você explica SQL com exemplos curtos... (o texto aqui é o "prompt" do agente)
```

Para criar um agente basta salvar um `.md` em `agentes/<departamento>/` (a lista recarrega sozinha) ou usar o formulário da aba.

**Ferramentas novas**: `ler_arquivo`, `listar_pasta`, `calcular`, `escrever_arquivo` e `listar_workspace` (os agentes escrevem só na pasta `workspace/`) e `executar_python`.

**Segurança dos agentes**

- Cada agente só enxerga as ferramentas da própria ficha; tentar usar outra é bloqueado.
- Escrita só em `workspace/`, sem `..`, caminhos absolutos ou links, só extensões de texto/código, até 512 KB.
- `ler_arquivo` respeita `PASTAS_PERMITIDAS` e nunca lê `token.txt`, `memoria.json`, chaves (`.ssh`, `.pem`...) nem os arquivos internos do Alfred.
- `executar_python` **sempre mostra o código num cartão e só roda se você aprovar** (sem resposta em 2 minutos, nega). Antes disso o código passa por uma verificação (sem arquivos, rede, sistema, `eval`, acesso a atributos internos) e roda em processo isolado, com limite de tempo, memória e saída. São travas fortes, mas não uma caixa-preta perfeita: leia o código antes de aprovar.
- Se texto de um site entrar na conversa, todos os agentes seguintes daquela pergunta ficam só com `acessar_site` e `data_hora` (uma página maliciosa não consegue mandar nenhum agente escrever, ler ou executar nada).
- Arquivos do workspace são entregues como texto puro, nunca como página.

## Segurança

- A interface exige senha (`token.txt`) em toda chamada e só aceita acesso por `localhost` ou IP (protege contra sites maliciosos tentando falar com o Alfred).
- Por padrão ele escuta só no próprio PC. Com `--rede`, qualquer aparelho da rede que tiver o link controla o Alfred: use só em Wi-Fi de confiança e nunca exponha a porta na internet.
- Varreduras são **somente leitura** e limitadas a `PASTAS_PERMITIDAS` (padrão: sua pasta pessoal).
- Os documentos enviados ficam só no seu computador (pasta `biblioteca/`); as conversas, em `conversas/`.
- Só abre os apps listados em `APPS` no `config.py`. Nenhuma ferramenta apaga, move ou edita arquivos.
- Para trocar a senha, apague o `token.txt` e reinicie.

## Ajustes

- Agentes: `AGENTES_AUTO`, `AGENTES_LIMIAR`, `MAX_AGENTES_PLANO` e os limites do executor (`EXEC_*`) em `config.py`.
- Modelos: `MODELO_LEVE` e `MODELO_PESADO` em `config.py` (leves: `llama3.2:3b`, `qwen2.5:3b`, `gemma2:2b`; pesados: `qwen2.5:7b`, `qwen2.5-coder:7b`, `llama3.1:8b`). Em PC de 8 GB de RAM, prefira o pesado até 7B e reduza `NUM_CTX_PESADO`.
- Tokens: `CONTEXTO_LIMITE_TOKENS`, `CONTEXTO_ORCAMENTO_TOKENS`, `MANTER_RECENTES`, `MAX_RESUMO_CHARS`.
- Porta da web: `WEB_PORTA` em `config.py` ou `--porta`.

## Próximos passos

- Voz (reconhecimento + fala), assim que você escolher a referência
- Leitura de PDFs escaneados (OCR)
- Agentes que usam o navegador e o calendário, quando você quiser liberar
