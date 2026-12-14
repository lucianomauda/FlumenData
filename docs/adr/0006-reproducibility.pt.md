# ADR-006: Reprodutibilidade

| | |
|---|---|
| Status | Aceito |
| Data | 2026-12-11 |
| Tarefas | 0.3 (versões), 1.4 e 1.5 (imagens), 1.8 (CI e Renovate), 1.10 (epoch de build por imagem) |

## Contexto

Uma tag é uma promessa que o publicador pode quebrar. O episódio do MinIO (ADR-001) mostrou isso: imagens de que a stack dependia foram removidas do Docker Hub. A mesma stack construída um mês depois com `latest`, com um `pip install` solto ou com um JAR baixado por URL na inicialização gera bytes diferentes e uma falha que não se reproduz. O FlumenData precisa construir as mesmas imagens a partir do mesmo commit em qualquer host, e precisa saber quando uma entrada travada mudou ou desapareceu.

## Decisão

Tudo que entra numa imagem ou num host é travado, e as versões travadas têm um só lugar.

1. **`versions.env` é a fonte única das versões.** Tags de imagem **e** digests `@sha256:` (o digest do índice multi-arquitetura), versões de JARs e binários com seus checksums SHA-256, versões das ferramentas do host e IDs de snapshot do apt são declarados ali e em nenhum outro lugar. Compose, `docker-bake.hcl`, Dockerfiles (por build args), scripts e docs o referenciam. Somente o `version-researcher` o altera, com evidência: notas de versão, digest do registry, checksum publicado.
2. **As imagens são construídas localmente com `docker buildx bake`** (`just build`), apenas a partir do `versions.env`. O `docker buildx bake` puro falha na validação de propósito, porque não passa o arquivo.
3. **Downloads acontecem no build e são verificados.** JARs e binários usam `ADD --checksum=sha256:...` ou um `sha256sum -c` explícito. Nada é baixado quando um container roda: nada de `spark.jars.packages`, nada de `spark.sql.hive.metastore.jars=maven`.
4. **O Python é travado com `uv`.** Cada imagem e ferramenta tem um `uv.lock` com hashes, gerado pelo `uv` travado (`just lock <image>`). Pacotes que precisam combinar com um componente da plataforma são conferidos contra o `versions.env` no build: `pyspark-client` precisa ser igual a `SPARK_VERSION` e o minor do Python igual a `PYTHON_VERSION` (ADR-011). O `hadoop-aws` precisa ser igual ao Hadoop embutido no Spark; senão o build do Spark falha.
5. **Pacotes do sistema vêm de um snapshot.** Os poucos upgrades do apt (glibc, locales e os pacotes Debian com correção publicada) vêm de `UBUNTU_SNAPSHOT` ou `DEBIAN_SNAPSHOT`, um arquivo datado via https, nunca do arquivo vivo. Só os pacotes nomeados são atualizados.
6. **A saída do build é determinística.** A revisão da imagem e o `SOURCE_DATE_EPOCH` vêm do último commit que tocou as entradas da imagem, então um commit só de docs mantém o cache de build. Configuração e scripts são instalados a partir de bind mounts com dono e modo explícitos e depois carimbados com o epoch (o `COPY` levaria os modos e mtimes do checkout para as camadas, e dois checkouts com umasks diferentes davam digests diferentes). O bytecode Python é compilado uma vez, depois da instalação, em um único processo: `compileall -j 1 --invalidation-mode checked-hash` com `PYTHONHASHSEED=0`. O `--compile-bytecode` padrão do `uv` usa processos paralelos cuja saída de marshal depende do estado do processo, o que produziu dois digests diferentes a partir do mesmo código em 2 de 12 builds com `--no-cache`.
7. **Duas exceções, ambas explícitas.**
    - *Âncoras de confiança* (por exemplo a fingerprint da chave de assinatura apt do Docker) são constantes no script que as usa, com fonte primária citada, para que um bump automático nunca as substitua em silêncio.
    - *GitHub Actions* são travadas por SHA completo do commit, com a versão em comentário, direto nos workflows, porque o `uses:` não consegue ler o `versions.env`. O Renovate as mantém atualizadas.
8. **As atualizações são automatizadas, mas revisadas.** O Renovate propõe bumps do `versions.env` e dos `uv.lock` em grupos que precisam andar juntos (stack Spark, stack Hive, Python, Docker Engine, `uv`, Airflow). Valores derivados (Hadoop, AWS SDK, checksums, snapshots) não têm manager no Renovate; o `version-researcher` os rederiva. Nada é mesclado automaticamente, e toda release que traz data de publicação espera três dias antes (imagens do ghcr.io e atualizações só de digest não trazem, então não esperam; veja o `renovate.json`).
9. **A CI verifica tudo.** A CI faz lint do `versions.env`, confere que os valores citados na página de compatibilidade batem com ele, rebaixa semanalmente todo artefato com checksum para as duas arquiteturas, verifica cada digest de imagem, confere assinaturas cosign onde publicadas, escaneia as imagens construídas com o Trivy contra uma tabela de riscos aceitos e reconstrói com `--no-cache` para comparar os digests com os do cache (o repro check).

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Travar apenas tags | Uma tag pode ser republicada ou removida; um digest e um checksum não mudam por baixo de nós |
| Travar em cada Dockerfile e arquivo compose | As versões seriam escritas duas vezes e divergiriam; um arquivo único deixa um revisor ver toda mudança |
| Baixar JARs do Maven em runtime (`spark.jars.packages`) | Exige internet na inicialização, não tem checksum e inviabiliza um servidor LAN offline |
| `pip install` sem lock | Não é repetível; dependências transitivas mudam |
| Confiar nas fontes apt da imagem base | Elas resolvem para o que o arquivo tiver no dia do build |

## Consequências

Positivas:

- Um build do mesmo commit dá os mesmos digests do BuildKit (manifest e config, registrados pelo `scripts/ci/record-images.sh`) na mesma arquitetura com o BuildKit travado, com ou sem cache, quando a tarefa 1.10 fechar a lacuna abaixo; o repro check semanal verifica isso.
- Um artefato removido ou republicado no upstream é pego pela CI, e não por um usuário.
- Nada é buscado em runtime, então uma stack cujas imagens já foram construídas e baixadas consegue subir sem acesso à internet (o caso do servidor na LAN, veja o [guia de instalação](../getting-started/installation.md)).
- Atualizar é uma mudança revisada em um único arquivo.

Negativas:

- Atualizar é trabalho deliberado: derivar a cadeia a partir de fontes primárias, atualizar digests e checksums e reconstruir.
- Os pins exigem manutenção: os IDs de snapshot são renovados à mão, e um snapshot precisa ser mais novo que a imagem base.
- Os builds precisam de rede na primeira vez (para buscar as entradas travadas) e depois que uma entrada muda.
- Lacuna conhecida, corrigida na tarefa 1.10: hoje um build com cache ainda pode diferir de um build limpo (o estágio `hive-dist` da imagem do Hive e a ordem do `COPY --from=venv` da imagem de testes), então o repro check pode apontar diferença até lá.
- Resíduo aceito: arquivos baixados com `ADD <url>` mantêm o horário de Last-Modified do servidor.
- O `docker buildx bake` não pode ser executado diretamente; as receitas (`just build`) são a entrada suportada.

## Implementação

- `versions.env`: todos os pins. `renovate.json`: grupos e managers.
- `docker-bake.hcl` e `images/*/Dockerfile`: build args, `ADD --checksum`, verificações do `verify-build.sh`, receitas de snapshot, o `compileall` em processo único.
- `images/*/uv.lock`, `tools/ci/uv.lock`: locks com hash; `just lock`, `just lock-ci`.
- `scripts/check-pins.sh`: rejeita referências de imagem sem digest e sobrescritas de chaves travadas vindas do `.env` ou do shell.
- `scripts/ci/`: `lint-versions.py`, `check-docs-versions.py`, `check-checksums.py`, `check-image-index.py`, `verify-signatures.sh`, `scan.sh`, `repro-check.sh`.
- `.github/workflows/ci.yml`: o pipeline e seu agendamento semanal.
- Procedimentos, grupos e as receitas de snapshot do apt estão na [matriz de compatibilidade](../reference/compatibility.md).

## Referências

- Docker `ADD --checksum`: <https://docs.docker.com/reference/dockerfile/#add---checksum>
- Builds reproduzíveis e `SOURCE_DATE_EPOCH`: <https://reproducible-builds.org/docs/source-date-epoch/>
- Lockfiles do `uv`: <https://docs.astral.sh/uv/concepts/projects/layout/#the-lockfile>
- Serviço de snapshot do Ubuntu: <https://documentation.ubuntu.com/server/how-to/software/snapshot-service/>
- [Plano, princípios P2 e P3, e seção 3](../roadmap/v2-plan.md)
- [Matriz de compatibilidade](../reference/compatibility.md)
