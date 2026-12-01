# Manual do módulo (molde)

Este arquivo é o que o Alfred lê quando o módulo está marcado [x]. Escreva como um manual curto:

- o que o módulo faz e quando usar;
- como chamar (comando_base + argumentos; o Alfred usa executar_modulo e você aprova no cartão);
- exemplos de uso e o que esperar da saída;
- limites e cuidados.

Campos do manifesto.json (todos opcionais):
- nome, descricao: como aparece na lista.
- tipo: "ferramenta" (tag CLI), "skill" ou "claude".
- comando_base: programa e argumentos fixos, rodados dentro da pasta do módulo, sem shell.
- guia_arquivo: manual dentro da pasta (padrão: CLAUDE.md, SKILL.md ou README.md, nessa ordem).
- ativo: valor inicial; o seletor MÓDULOS guarda sua escolha em modulos_estado.json.
- saida_confiavel: true só para módulos seus; senão a saída é tratada como texto de terceiros.
