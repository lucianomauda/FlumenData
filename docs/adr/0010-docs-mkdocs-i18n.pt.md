# ADR-010: Documentação com MkDocs Material e i18n estático

| | |
|---|---|
| Status | Aceito |
| Data | 2026-12-11 |
| Tarefas | 1.8 (build da documentação na CI), 1.9 (documentação da fase 1) |

## Contexto

O dono do projeto e os usuários leem em dois idiomas, inglês e português do Brasil, e a documentação precisa ficar sincronizada (princípio P1). O site é estático, gerado a partir de Markdown no repositório, e as ferramentas precisam seguir as mesmas regras de fixação do resto da stack (ADR-006).

## Decisão

1. **Material for MkDocs com `mkdocs-static-i18n`**, na estrutura por *sufixo*: `docs/<caminho>/nome.md` é inglês e `docs/<caminho>/nome.pt.md` é português. O par do README é `README.md` e `README_PT.md`. Toda página existe nos dois idiomas, com os mesmos títulos, tabelas e blocos de código.
2. **O `mkdocs` fica abaixo da versão 2.** O `tools/ci/pyproject.toml` declara `mkdocs<2` com um comentário: o MkDocs 2.x é uma reescrita sem a API de plugins que o Material e o plugin de i18n usam, então o projeto fica na 1.x até que ambos o suportem.
3. **As ferramentas são travadas como todo o resto.** `mkdocs`, `mkdocs-material` e `mkdocs-static-i18n` são travados com hashes em `tools/ci/uv.lock`, e a CI os executa na imagem de ferramentas de CI travada. O `mkdocs.yml` usa a sintaxe 1.x do `mkdocs-static-i18n`.
4. **O build é estrito.** O `mkdocs build --strict` falha com link quebrado, entrada ausente no nav ou âncora ausente (`validation.nav.omitted_files: warn` e `validation.links.anchors: warn`, que o `--strict` transforma em erros).
5. **A paridade é verificada por script.** O `scripts/check-bilingual.py` falha quando uma página não tem gêmea ou quando um par difere na estrutura: níveis de título, linhas e colunas de tabelas, linguagens e tamanhos de blocos de código, e links. Texto, redação dos títulos e comentários em blocos de código podem diferir, que é o que uma tradução é.
6. **Âncoras estáveis.** O título em português geraria outro slug. Um título para o qual outra página ou um script aponta recebe um id explícito com `attr_list`, idêntico nos dois idiomas (`## Próximos passos {#next-steps}`). O script de bootstrap imprime um link para uma âncora assim.
7. **Páginas novas entram no nav**, e títulos que diferem em português entram em `nav_translations`. Os ADRs são `docs/adr/NNNN-titulo-curto.md` e `.pt.md`, com as seções Contexto, Decisão, Alternativas consideradas e Consequências.
8. **Versões em prosa vêm do `versions.env`.** A página de compatibilidade as cita, e o `scripts/ci/check-docs-versions.py` falha a CI quando um valor ali difere do `versions.env`. As outras páginas apontam para ela em vez de repetir números.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Zensical, o sucessor do Material | Ainda não tem i18n nativo. Migrar quando tiver |
| MkDocs 2.x | Reescrita sem a API de plugins que o Material e o plugin de i18n precisam |
| A estrutura por pastas do `mkdocs-static-i18n` (`docs/en/`, `docs/pt/`) | A estrutura por sufixo mantém os dois arquivos de uma página lado a lado, o que deixa a paridade fácil de ver num diff |
| Só inglês | O projeto é bilíngue por regra (P1) |

## Consequências

Positivas:

- O leitor troca de idioma na mesma página, e o revisor vê os dois arquivos no mesmo diff.
- Links quebrados, âncoras ausentes e traduções faltantes quebram a CI em vez de chegar ao site.
- As ferramentas de documentação não derivam: o mesmo lock gera o site no notebook e na CI.

Negativas:

- Toda mudança custa duas edições. É intencional, mas deixa o trabalho de documentação mais lento.
- A verificação de estrutura não diz se a tradução é fiel. Um revisor ainda lê os dois.
- Os ids de âncora explícitos são manuais. Esquecer um num título que é alvo de link quebra o build estrito (é a falha desejada).
- A documentação fica presa ao MkDocs 1.x até que o Material e o plugin de i18n suportem a 2.x, ou até a migração para o Zensical.

## Implementação

- `mkdocs.yml`: tema, plugin `i18n` (sufixo), `nav_translations`, `validation`, extensões Markdown (`attr_list`, `admonition`, `toc`, Mermaid via `pymdownx.superfences`).
- `docs/assets/styles/brand.css` e `docs/assets/images/`: a identidade visual. A folha de estilo é a referência da paleta. O logo horizontal é para o cabeçalho e os READMEs (um arquivo para fundo escuro e um para fundo claro), e o vertical, para a página inicial; o símbolo nunca tem menos de 48 px de largura e, abaixo disso, usa-se o favicon simplificado.
- `tools/ci/pyproject.toml` e `tools/ci/uv.lock`: as ferramentas travadas; `scripts/ci/py.sh` e `scripts/ci/lint.sh mkdocs bilingual` as executam.
- `scripts/check-bilingual.py` e `scripts/ci/check-docs-versions.py`.
- O job `docs` do `.github/workflows/ci.yml`.

## Referências

- Material for MkDocs: <https://squidfunk.github.io/mkdocs-material/>
- `mkdocs-static-i18n`: <https://github.com/ultrabug/mkdocs-static-i18n>
- [Plano, princípio P1 e seção 3](../roadmap/v2-plan.md)
- [ADR-006: Reprodutibilidade](0006-reproducibility.md)
