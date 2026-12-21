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
3. **Downloads acontecem no build e são verificados.** JARs e binários usam `ADD --checksum=sha256:...` ou um `sha256sum -c` explícito. Os jars vêm do Maven Central; o CI pede primeiro ao espelho dele mantido pelo Google, porque o Central recusa os endereços que os runners hospedados compartilham. O servidor não importa: é o checksum do `versions.env` que decide o que é aceito. Nada é baixado quando um container roda: nada de `spark.jars.packages`, nada de `spark.sql.hive.metastore.jars=maven`.
4. **O Python é travado com `uv`.** Cada imagem e ferramenta tem um `uv.lock` com hashes, gerado pelo `uv` travado (`just lock <image>`). Pacotes que precisam combinar com um componente da plataforma são conferidos contra o `versions.env` no build: `pyspark-client` precisa ser igual a `SPARK_VERSION` e o minor do Python igual a `PYTHON_VERSION` (ADR-011). O `hadoop-aws` precisa ser igual ao Hadoop embutido no Spark; senão o build do Spark falha.
5. **Pacotes do sistema vêm de um snapshot.** Os poucos upgrades do apt (glibc, locales e os pacotes Debian com correção publicada) vêm de `UBUNTU_SNAPSHOT` ou `DEBIAN_SNAPSHOT`, um arquivo datado via https, nunca do arquivo vivo. Só os pacotes nomeados são atualizados. Todo `apt-get update` num Dockerfile leva `-o APT::Update::Error-Mode=any`: sem isso o apt sai com 0 quando o arquivo não pode ser alcançado e o `--only-upgrade` responde "already the newest version", então uma falha de rede daria uma imagem sem as correções de segurança e um build verde (o `just lint dockerfile-apt` impõe a opção).
6. **A saída do build é determinística, por imagem.** O label de revisão e o `SOURCE_DATE_EPOCH` de cada imagem vêm do último commit que mudou o que *aquela imagem* consome: `images/<nome>/`, `conf/<nome>/`, `docker-bake.hcl` e as chaves do `versions.env` que ela usa. As chaves não são uma lista mantida à mão: o `scripts/ci/build-plan.sh` imprime a definição do bake com cada chave trocada por um marcador único e toma as chaves cujo marcador aparece no alvo. Isso funciona porque um build arg do bake tem o mesmo nome da sua chave do `versions.env`, uma convenção que o script impõe (um arg que não é uma chave interrompe o build), e por dois acoplamentos (as validações de variáveis aceitam qualquer string não vazia, e labels e tags usam `${CHAVE}` diretamente, sem nenhuma função aplicada a uma chave). O histórico é seguido só pelo primeiro pai, então um label de revisão identifica um único conjunto de entradas: um merge que traz uma mudança nas entradas de uma imagem é ele mesmo o commit que as mudou, e depois dele a revisão é o commit do merge. O script também impõe que as entradas sejam o que ele vigia: todo alvo do grupo `default` constrói a partir do contexto `.` com `dockerfile = images/<nome>/Dockerfile`, e o `Dockerfile.dockerignore` dele começa com `*` e re-inclui só `images/<nome>/` e `conf/<nome>/`, o que limita tudo que `COPY`, `ADD` e bind mounts conseguem ler; todo alvo do `stack` também está no `default`; e nenhum atributo do bake além de `args`, `attest`, `context`, `dockerfile`, `labels`, `output` e `tags` (e `target` e `platforms`) é permitido, então nada de `secret`, `ssh`, `network` ou `entitlements`. Assim, um commit só de docs, um comentário editado no `versions.env` ou o aumento de versão de uma chave que outra imagem usa não move nada, e uma mudança em `images/hive` reconstrói só o Hive. Alterações não commitadas nas entradas acrescentam `-dirty` à revisão, e o `just up` e o `just test` só pulam o build de uma imagem quando o label local é igual a uma revisão calculada que é um commit limpo (40 caracteres hexadecimais, ou 64 em um repositório SHA-256), e se recusam a rodar com epoch ou revisão forçados. Três regras mantêm o cache honesto (a segunda em todo estágio, com `COPY --link --from` rejeitado; a verificação também rejeita `RUN --mount=type=cache`, uma diretiva `# syntax=` e um heredoc que nunca termina; uma referência `$` em `FROM` ou `COPY --from` é conferida contra todo estágio local que poderia casar, então falha fechada), porque o BuildKit usa como chave de um `RUN` os build args declarados acima dele, e uma camada escrita em um epoch antigo seria reaproveitada com as datas de arquivo desse epoch: todo estágio que tem um `RUN` declara `ARG SOURCE_DATE_EPOCH` antes dele, e nenhum estágio tem um `COPY --from` de um estágio que tem um `RUN` antes do seu próprio primeiro `RUN`. A terceira mantém os downloads fora do alcance do epoch: um `ADD --checksum` nunca vem depois de um `RUN` do seu estágio, porque o BuildKit liga o `ADD` às camadas anteriores e um epoch novo baixaria os jars de novo (o Maven Central responde HTTP 429 aos runners de CI que compartilham endereços). Os downloads ficam em estágios `FROM scratch` sem `RUN` (`hive-jars`, `spark-jars`, `python-*`), ligados só ao nome do arquivo e ao checksum, e o estágio que precisa deles os pega de lá. Os jars são instalados a partir de um bind mount, então recebem o epoch como data e a imagem não depende de qual servidor os enviou (um espelho envia outra data `Last-Modified`). O `scripts/ci/check-dockerfile-epoch.sh` (`just lint dockerfile-epoch`) impõe as três como uma proteção barata, e a verificação semanal de cache obsoleto é a autoridade final. Chaves que mudam o comportamento do shell, do Docker, do buildx ou do git quando exportadas (`PATH`, `DOCKER_HOST`, `BUILDX_*`, `GIT_*`, as variáveis de proxy e de confiança TLS, `GODEBUG`, `DOCKER_DEFAULT_PLATFORM`, `DOCKER_CONTENT_TRUST*`, `TMPDIR`, ...) são rejeitadas no `versions.env` (sem diferenciar maiúsculas de minúsculas, com um autoteste que roda no `just lint versions`), porque toda chave é exportada para essas ferramentas durante o build. Configuração e scripts são instalados a partir de bind mounts com dono e modo explícitos e depois carimbados com o epoch (o `COPY` levaria os modos e mtimes do checkout para as camadas, e dois checkouts com umasks diferentes davam digests diferentes). O bytecode Python é compilado uma vez, depois da instalação, em um único processo: `compileall -j 1 --invalidation-mode checked-hash` com `PYTHONHASHSEED=0`. O `--compile-bytecode` padrão do `uv` usa processos paralelos cuja saída de marshal depende do estado do processo, o que produziu dois digests diferentes a partir do mesmo código em 2 de 12 builds com `--no-cache`.
7. **Duas exceções, ambas explícitas.**
    - *Âncoras de confiança* (por exemplo a fingerprint da chave de assinatura apt do Docker) são constantes no script que as usa, com fonte primária citada, para que um bump automático nunca as substitua em silêncio.
    - *GitHub Actions* são travadas por SHA completo do commit, com a versão em comentário, direto nos workflows, porque o `uses:` não consegue ler o `versions.env`. O Renovate as mantém atualizadas.
8. **As atualizações são automatizadas, mas revisadas.** O Renovate propõe bumps do `versions.env` e dos `uv.lock` em grupos que precisam andar juntos (stack Spark, stack Hive, Python, Docker Engine, `uv`, Airflow). Valores derivados (Hadoop, AWS SDK, checksums, snapshots) não têm manager no Renovate; o `version-researcher` os rederiva. Nada é mesclado automaticamente, e toda release que traz data de publicação espera três dias antes (imagens do ghcr.io e atualizações só de digest não trazem, então não esperam; veja o `renovate.json`).
9. **A CI verifica tudo.** A CI faz lint do `versions.env`, confere que os valores citados na página de compatibilidade batem com ele, rebaixa semanalmente todo artefato com checksum para as duas arquiteturas, verifica cada digest de imagem, confere assinaturas cosign onde publicadas, escaneia as imagens construídas com o Trivy contra uma tabela de riscos aceitos, reconstrói com `--no-cache` para comparar os digests com os do cache (o repro check) e constrói cada imagem em dois epochs para provar que um build em cache é igual a um build limpo (a verificação de cache obsoleto, ou stale-cache check, um job semanal separado do CI que antes prova, com uma sonda só de cache, que o cache está presente).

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

- Um build do mesmo commit dá os mesmos digests do BuildKit (manifest e config, registrados pelo `scripts/ci/record-images.sh`) na mesma arquitetura com o BuildKit travado, com ou sem cache, e em qualquer epoch em que o cache tenha sido criado; o repro check e a verificação de cache obsoleto semanais verificam isso.
- Um artefato removido ou republicado no upstream é pego pela CI, e não por um usuário.
- Nada é buscado em runtime, então uma stack cujas imagens já foram construídas e baixadas consegue subir sem acesso à internet (o caso do servidor na LAN, veja o [guia de instalação](../getting-started/installation.md)).
- Atualizar é uma mudança revisada em um único arquivo.

Negativas:

- Atualizar é trabalho deliberado: derivar a cadeia a partir de fontes primárias, atualizar digests e checksums e reconstruir.
- Os pins exigem manutenção: os IDs de snapshot são renovados à mão, e um snapshot precisa ser mais novo que a imagem base.
- Os builds precisam de rede na primeira vez (para buscar as entradas travadas) e depois que uma entrada muda.
- Uma mudança no `docker-bake.hcl`, até um comentário, reconstrói todas as imagens, porque todas dependem dele.
- Uma vez só, depois da tarefa 1.10: até então um build com cache podia diferir de um build limpo (o estágio `hive-dist` da imagem do Hive não tinha `ARG SOURCE_DATE_EPOCH`, e a imagem de testes fazia `COPY --from=venv` antes do primeiro `RUN`). Os dois foram corrigidos, mas um cache de build local criado antes da mudança ainda guarda camadas com datas de arquivo antigas: rode `docker builder prune -a` uma vez (e `docker buildx prune -a --builder <nome>` se você usa um builder separado) depois de baixar a mudança. É uma precaução: as novas chaves de cache não casam com as camadas obsoletas antigas, que apenas ficariam sem uso. A CI não exige nenhuma ação: o prefixo da chave de cache passou a `buildx-r2-`, então os caches anteriores nunca são restaurados.
- Resíduo aceito: arquivos baixados com `ADD <url>` mantêm o horário de Last-Modified do servidor.
- O `docker buildx bake` não pode ser executado diretamente; as receitas (`just build`) são a entrada suportada.

## Implementação

- `versions.env`: todos os pins. `renovate.json`: grupos e managers.
- `docker-bake.hcl` e `images/*/Dockerfile`: build args, `ADD --checksum`, verificações do `verify-build.sh`, receitas de snapshot, o `compileall` em processo único.
- `images/*/uv.lock`, `tools/ci/uv.lock`: locks com hash; `just lock`, `just lock-ci`.
- `scripts/check-pins.sh`: rejeita referências de imagem sem digest e sobrescritas de chaves travadas vindas do `.env` ou do shell.
- `scripts/ci/`: `lint-versions.py`, `check-docs-versions.py`, `check-checksums.py`, `check-image-index.py`, `verify-signatures.sh`, `scan.sh`, `repro-check.sh`.
- `scripts/ci/build-plan.sh` (epoch, revisão e chaves usadas por imagem; `just build`, `just up` e `just test` passam por ele), `scripts/ci/check-dockerfile-epoch.sh` (a regra de cache dos Dockerfiles) e `scripts/ci/stale-cache-check.sh` (um build em cache em um epoch novo é igual a um build limpo).
- `.github/workflows/ci.yml`: o pipeline e seu agendamento semanal.
- Procedimentos, grupos e as receitas de snapshot do apt estão na [matriz de compatibilidade](../reference/compatibility.md).

## Referências

- Docker `ADD --checksum`: <https://docs.docker.com/reference/dockerfile/#add---checksum>
- Builds reproduzíveis e `SOURCE_DATE_EPOCH`: <https://reproducible-builds.org/docs/source-date-epoch/>
- Lockfiles do `uv`: <https://docs.astral.sh/uv/concepts/projects/layout/#the-lockfile>
- Serviço de snapshot do Ubuntu: <https://documentation.ubuntu.com/server/how-to/software/snapshot-service/>
- [Plano, princípios P2 e P3, e seção 3](../roadmap/v2-plan.md)
- [Matriz de compatibilidade](../reference/compatibility.md)
