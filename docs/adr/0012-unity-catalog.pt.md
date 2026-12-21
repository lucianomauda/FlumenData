# ADR-012: Prova de conceito do Unity Catalog OSS 0.8 e o go/no-go

| | |
|---|---|
| Status | Aceito (2026-12-20, o dono do projeto confirmou o no-go): no-go como catálogo padrão da 2.0; o profile `uc` fica como experimento |
| Data | 2026-12-20 |
| Tarefas | 5.3 (prova de conceito); 2.6 (Spark 4.3, Delta 4.5, os jars do conector) |

## Contexto

O [ADR-002](0002-hive-metastore-catalog.md) escolheu o Hive Metastore para as fases 1 a 4 e deixou o Unity Catalog (UC) como prova de conceito na fase 5, porque o Trino de código aberto removeu a integração com o UC na versão 473 e o UC precisa ser avaliado isoladamente antes de poder virar o padrão. A tarefa 5.3 é essa avaliação. A pergunta que ela responde: o UC deve substituir o Hive Metastore como catálogo do FlumenData, ser oferecido ao lado dele ou ficar de fora?

As versões testadas: Unity Catalog OSS 0.8.0 (servidor e o conector Spark `unitycatalog-spark_4.3_2.13`), Spark 4.3.0, Delta Lake 4.5.0, Trino 484, PostgreSQL 18.7, RustFS como armazenamento de objetos.

## O que foi testado

O profile `uc` roda o servidor UC (limite de 1 GB) ao lado da stack principal. O servidor guarda seus metadados no PostgreSQL da stack (banco e role próprios, schema criado pelo próprio passo `--upgrade-schema` do servidor), guarda as tabelas gerenciadas no RustFS e só é alcançável na rede do motor: não publica porta e o gateway não o roteia. Uma sessão Spark Connect registra o catálogo por conta própria (`spark.sql.catalog.uc = io.unitycatalog.spark.UCSingleCatalog`); a configuração do cluster não menciona o UC, então o `spark_catalog` (Hive Metastore e Delta) fica intacto. A execução do QA (`just up uc sql`, `just test -m "not large"`, log `5.3-qa-2-20261220-125947.log`) deu 167 aprovados, 3 xfailed (a limitação conhecida do `LOCATION` explícito) e 0 falhas; o módulo `large` não foi executado com o `uc`.

| Pergunta | Resultado |
|---|---|
| Nomes de três níveis pelo Spark Connect, ao lado do Hive Metastore na mesma sessão | Funciona. `SELECT ... FROM uc.schema.t JOIN spark_catalog.db.t`, `CREATE TABLE ... AS SELECT` nos dois sentidos e `USE uc` funcionam. O `spark_catalog` continua sendo o catálogo padrão |
| Tabelas Delta gerenciadas no RustFS | Funciona, sem `LOCATION`: a tabela fica em `s3://lakehouse/uc/__unitystorage/catalogs/<id>/tables/<id>`. O UC a torna uma tabela *gerenciada pelo catálogo* (Delta com reader version 3 e os recursos `catalogManaged`, `rowTracking`, `deletionVectors`, `columnMapping` por nome, `v2Checkpoint`, `inCommitTimestamp`). Os commits passam pelo catálogo (`_delta_log/_staged_commits/`) |
| DML e operações de tabela | `INSERT`, `UPDATE` (deletion vectors), `DELETE`, `MERGE`, `DESCRIBE HISTORY`, `VERSION AS OF`, `OPTIMIZE`, `RESTORE`, `VACUUM`, `ALTER TABLE ADD COLUMNS` e `DataFrame.saveAsTable` funcionam |
| Tabelas externas | Funcionam sob uma external location (`s3://lakehouse/uc-external/`). O UC aceitou uma criada sob a raiz *gerenciada*, que a documentação dele diz recusar; uma fora de qualquer external location é recusada com `S3 bucket configuration not found` |
| Remoção de tabelas | Os arquivos de uma tabela gerenciada são apagados pelo worker de limpeza do servidor cerca de três minutos depois do drop (`server.storage-cleanup.initial-delay` mais o intervalo do worker); os arquivos de uma tabela externa nunca são tocados. `DROP SCHEMA` sem `CASCADE` recusa enquanto houver tabelas |
| Estado | A credencial, as external locations e o catálogo sobrevivem a `down` e `up` (ficam no PostgreSQL) |
| Trino 484 | **Não enxerga o UC.** Não existe catálogo do Trino para o UC (o Trino de código aberto removeu a integração na 473), então `SHOW CATALOGS` não tem `uc` e `uc.schema.t` falha com `Catalog 'uc' not found`; isso é verdadeiro por construção, não um limite medido. O que foi testado: (1) o **Spark** registrando no Hive Metastore o caminho de uma tabela gerenciada do UC (`CREATE TABLE ... LOCATION`) falha com o `DELTA_PATH_BASED_ACCESS_TO_CATALOG_MANAGED_TABLE_BLOCKED` do Delta (o erro é do Delta do Spark, não do Trino). (2) O **conector Delta do próprio Trino** (catálogo `delta`, schema `fdsmoke_uctrino`) apontado para o caminho de uma tabela gerenciada do UC e para o de uma tabela externa do UC: `system.register_table` responde `register_table procedure is disabled` (o Trino da stack o mantém desligado), e `CREATE TABLE ... WITH (location = ...)` sobre cada caminho responde `Using CREATE [OR REPLACE] TABLE with an existing table content is disallowed, instead use the system.register_table() procedure`. Portanto o Trino não leu nenhum dos dois caminhos; o que ele faria com o procedimento ligado não foi testado. (3) O local de uma tabela externa do UC registrado no Hive Metastore **pelo Spark** (`CREATE TABLE spark_catalog... USING DELTA LOCATION`) é lido pelo Trino (uma tabela Delta comum), e uma cópia feita com `CREATE TABLE spark_catalog... AS SELECT` também é legível. A rota Iceberg REST que o UC expõe não foi tentada |
| Superset | Lê só pelo Trino, então vê exatamente o que o Trino vê: nada do UC |
| Credenciais | Veja abaixo |
| Memória | Veja abaixo |

### Credential vending e menor privilégio

O servidor pode entregar credenciais temporárias aos clientes (`temporary-table-credentials`, `temporary-path-credentials`). Com o padrão `server.s3-compatible-storage.static-key-vending=endpoint-only` ele envia só o endpoint e a flag de path-style: `aws_temp_credentials` é `null` e o cliente traz a própria chave S3. O FlumenData mantém esse padrão, então o Spark continua usando a chave de carga de trabalho do seu ambiente, e **as permissões do UC não são aplicadas no armazenamento**: qualquer cliente que tenha a chave S3 lê todos os objetos, diga o UC o que disser. A alternativa `static-key` entregaria o mesmo par de chaves, sem restrição, a todo chamador.

Com uma credencial STS (`role_arn` e `sts_endpoint` apontando para o RustFS) o servidor devolveu credenciais temporárias com chave de acesso, segredo e session token, válidas por uma hora. Um catálogo `ucsts` sobre essa credencial criou, escreveu e leu uma tabela gerenciada pelo Spark. O que **não** foi verificado: que o RustFS aplica uma session policy para restringir essas credenciais ao caminho de uma tabela, e que o Spark usou o token entregue e não a própria chave do ambiente. Sem as duas coisas, o vending por STS muda a duração das credenciais, mas não quem lê o quê.

A receita da sondagem com STS (chamadas REST de dentro da rede do cluster, com a chave de carga de trabalho, removidas depois): `POST /credentials` com `purpose: STORAGE` e `s3_compatible_access_key` com o par de chaves mais `role_arn: arn:aws:iam:::role/uc-tables` e `sts_endpoint: http://rustfs:9000`; `POST /external-locations` sobre `s3://lakehouse/uc-sts` com essa credencial, o endpoint e `path_style_access: true`; `POST /catalogs` com esse `storage_root`; depois `POST /temporary-path-credentials` para um caminho abaixo dele. O bootstrap não oferece essa variante: ela não foi verificada de ponta a ponta.

O servidor guarda o segredo S3 criptografado no PostgreSQL (a chave é `UC_CREDENTIAL_ENCRYPTION_KEY`, gerada por `scripts/gen-secrets.sh`). O bootstrap que cria a credencial roda como um hook `post_start` do Compose (veja "Desvio do ADR-005" abaixo) e recebe a chave S3 só no ambiente desse hook: ela não está nem no ambiente configurado do container nem no ambiente do processo do servidor (verificado no container em execução).

### Variáveis

O servidor lê toda variável de ambiente `UC_<CHAVE>` como uma das suas configurações. Duas são feitas para ele e mantêm essa forma: `UC_DB_PASSWORD` e `UC_CREDENTIAL_ENCRYPTION_KEY` no `.env` (geradas por `scripts/gen-secrets.sh`; o Compose as repassa como `UC_HIBERNATE_CONNECTION_PASSWORD` e `UC_SERVER_CREDENTIAL_ENCRYPTION_KEY`, que o servidor lê). As variáveis do próprio FlumenData usam o prefixo `FD_UC_`, para que uma configuração futura do servidor não as capture: `FD_UC_CATALOG`, `FD_UC_STORAGE_ROOT`, `FD_UC_EXTERNAL_ROOT` (o nome do catálogo e as raízes de armazenamento gerenciado e externo), `FD_UC_HOST` e `FD_UC_PORT` (onde o healthcheck e o bootstrap alcançam a API, padrão `127.0.0.1:8080`), `FD_UC_JAVA_OPTS` e `FD_UC_SKIP_SCHEMA_UPGRADE`. O entrypoint as remove do ambiente antes de iniciar a JVM.

### Desvio do ADR-005, decisão 4

A decisão 4 do [ADR-005](0005-compose-include-profiles.md) faz do trabalho de inicialização um serviço one-shot que um serviço de longa duração consome com `depends_on: condition: service_completed_successfully`. O bootstrap do catálogo não a segue, pelo seguinte motivo: ele precisa da API do servidor, então o one-shot teria de rodar depois do servidor, e nenhum serviço do profile pode depender dele. Como serviço separado, terminou em `container flumendata-unity-catalog-init-1 exited (0)` e o `just up` falhou com `error: recipe up failed with exit code 1` (logs `5.3-explore-a-20261220-110148.log` linhas 30 e 31 e `5.3-explore-b-20261220-111058.log` linhas 16 e 17, Compose 5.8.1): o `up --wait` trata um container encerrado de que ninguém depende como erro.

O bootstrap é, então, um hook `post_start` do container `unity-catalog`, que executa o `uc-bootstrap` (idempotente) depois de cada início feito pelo `up`. Uma primeira versão o rodava como processo em segundo plano do entrypoint; o hook a substituiu porque as duas condições fixadas para ele valem no Compose 5.8.1, testadas numa sessão descartável (`5.3-fix-2`): o `up --wait` falha quando o hook sai com código diferente de zero (`unity-catalog hook exited with status 3`, código de saída 1), e o `environment` do hook é separado do do container, então a chave S3 não está na configuração do container. A alternativa não adotada é um container de inicialização `pre_start`, que rodaria antes de a API existir.

O hook roda quando o `up` inicia ou recria o container, não quando o `up` o encontra rodando, então não é um laço de repetição. Testado com um hook que falha (uma raiz de storage que o bootstrap rejeita, num arquivo de override descartável; logs `5.3-fix-7` e `5.3-fix-8`): o primeiro `up` recriou o container e devolveu 1 com a linha `unity-catalog hook exited with status 1: uc-bootstrap: a value has a character that needs JSON escaping`; o mesmo `up` de novo, sem nada mudar, devolveu 0 em poucos segundos e não rodou o hook, porque o container estava rodando e saudável (o catálogo `uc` persiste no PostgreSQL depois do primeiro início bem-sucedido). A nova tentativa depois de uma falha é `docker compose --profile uc up -d --wait --force-recreate unity-catalog`, que roda o hook de novo mesmo com a configuração inalterada (ele também inicia de novo os `postgres-init` e `storage-init`, idempotentes; `--no-deps` recria só o servidor). Um hook que termina bem não imprime nada na saída do `up`. Uma mudança no `environment` do hook (por exemplo uma chave S3 rotacionada) muda o hash de configuração do serviço (`docker compose config --hash` dá um valor diferente), então o próximo `just up uc` recria o container e o hook grava a chave nova. O hook herda o ambiente do container, então o `FD_UC_CATALOG` é definido uma vez, no bloco do serviço (um hook que o imprimiu mostrou o valor, `5.3-fix-8`).

A consequência: depois do primeiro início bem-sucedido, um bootstrap que falha (por exemplo depois de a chave S3 ou a chave de criptografia mudarem) faz o `just up` falhar e aparece na saída dele; não aparece como container não saudável, porque o healthcheck só exige que o catálogo exista, e ele persiste no PostgreSQL. No primeiro início de todos ainda não há catálogo, então o container também não fica saudável. O hook não roda de novo quando o Docker reinicia o container sozinho; o catálogo, então, já existe.

### Autenticação e autorização

O profile roda com `server.authorization=disable`: a API não tem login, e o que a protege é a rede (só a rede do motor, nenhuma porta publicada, não roteada pelo gateway). Quem alcançar a porta 8080 a partir dessa rede lê e altera o catálogo, inclusive as definições de credenciais guardadas (o segredo em si nunca é devolvido).

A autorização foi sondada com `UC_SERVER_AUTHORIZATION=enable` e sem provedor de identidade. O UC 0.8.0 inicia, responde `401 UNAUTHENTICATED` a uma requisição sem token e a um token errado, e aceita o token de administrador que o `AdminTokenCommand` do servidor (o `bin/uc-admin-token` da árvore upstream) assina com a própria chave, então o mecanismo é utilizável. Ele não está integrado ao FlumenData, por quatro motivos:

- A chave de assinatura é gerada no início, no `etc/conf` em memória, então o token de administrador morre a cada reinício. Antes é preciso uma chave estável (`server.token-signing-private-key-file`, um segredo gerado).
- O healthcheck, o bootstrap e o catálogo Spark (`spark.sql.catalog.uc.token`) precisariam, cada um, de um token, e o servidor Spark Connect não tem onde guardar um por usuário: o token é uma configuração de sessão, então cada cliente o poria na própria sessão.
- Tokens por usuário vêm de um provedor de identidade OAuth externo; o UC não tem login por senha.
- A autorização ligada protegeria a API e as permissões dentro dela, não os arquivos no RustFS (veja a seção de credenciais acima).

Por isso o gateway não roteia o UC e a decisão trata a autorização como inacabada.

### Memória

| Medição | Ocioso | Depois do uso | Limite |
|---|---|---|---|
| Execuções de exploração (host de desenvolvimento, as tabelas e consultas desta tarefa) | 328 a 358 MiB | 357 a 408 MiB; pico de 500 MiB no cgroup (524189696 bytes, com page cache) | 1 GiB |
| Execução do QA (`just up uc sql`, `-m "not large"`) | 360 MiB | 364 MiB depois da suíte; pico no cgroup de 387100672 bytes (369 MiB) | 1 GiB |

A linha de 1 GB do plano (seção 4.1) se sustenta: as opções da JVM limitam o heap a 512 MB e as áreas fora do heap, e o conjunto de trabalho fica abaixo da metade do limite.

Quais profiles podem rodar ao lado do `uc`, na moldura do próprio plano (soma dos limites contra 16 GiB): o núcleo com `uc` soma 13 GiB (15 GiB com o container de testes) e cabe; o núcleo com `uc` e `sql` soma 16 GiB, o mesmo que o núcleo com `bi`; o núcleo com `uc` e `orchestration` soma cerca de 14,6 GiB (12 + 1 + 1,5 + 0,06 do socket proxy; 16,6 GiB com o container de testes); o núcleo com `uc` e `bi` soma 17 GiB (12 + 1 + 3 do Trino + 1 do Superset), mais que 16 GiB. O QA rodou a combinação com `sql` num host de 24 GiB e não capturou o valor da VM inteira.

### Achados operacionais

- A imagem upstream (Alpine 3.20, cujo suporte acabou em abril de 2026, Java 17, uma árvore de código-fonte de 1,1 GB com cache do Coursier) não é usada. A imagem do FlumenData pega os 281 jars do classpath do servidor dela em tempo de build (num estágio de build sem rede), achatados, sobre o JRE Temurin 21 fixado da imagem do Hive. O servidor roda no Java 21 sem problemas. A imagem tem 837 MB. O `images/unitycatalog/classpath-amd64.txt` e o `classpath-arm64.txt` listam o sha256 e o nome de cada jar na ordem do classpath upstream, uma lista por arquitetura porque os dois manifests do índice fixado diferem em um jar (a biblioteca nativa do brotli4j da plataforma; os outros 280 são idênticos). O build escolhe a lista por `TARGETARCH` e falha quando os jars extraídos diferem dela (uma troca de `UNITYCATALOG_IMAGE` mostra quais jars mudaram no diff desses arquivos, regenerados para as duas arquiteturas por `scripts/uc-classpath.sh`, que cria containers sem iniciá-los e não precisa de emulação), e o servidor inicia com essa ordem (dois conjuntos de classes existem em dois jars, `commons-logging` e `spring-jcl`, então a ordem faz parte do comportamento). A lista arm64 foi conferida contra o manifest arm64 do índice fixado, mas nenhum build arm64 foi executado (o host de teste não tem emulação arm64): só o `linux/amd64` está testado.
- O servidor não consegue iniciar com `etc/conf` somente leitura: sem um arquivo de chave de assinatura ele grava um par de chaves ali. O container monta um tmpfs pequeno para isso, então o par é regenerado a cada início (ele assina tokens, que a autorização desligada nunca emite).
- Nenhum jar novo foi necessário no Spark: o conector (`unitycatalog-spark_4.3_2.13-0.8.0.jar`) precisa só de classes que o Spark e os jars do Delta já trazem. As dependências Maven que ele declara (`jackson-dataformat-xml`, a ferramenta ANTLR, `woodstox`, `jackson-databind-nullable`) não são referenciadas pelas classes dele, e os jars de cliente e hadoop dele são os mesmos arquivos (mesmo sha256) dos dois jars do UC que o Delta 4.5.0 já precisa.
- O servidor registra um `403` quando pergunta ao RustFS a região do bucket (a chave de carga de trabalho não pode chamar `GetBucketLocation`) e usa `us-east-1`; e um aviso das classes `S3FileIO` do Iceberg que ele traz. Ambos são inofensivos.
- O healthcheck é uma chamada real à API e também exige o catálogo `uc`, e o bootstrap é um hook que o `up` espera, então o `up --wait` só retorna depois que o bootstrap (credencial, duas external locations, catálogo) terminou.
- Trivy na imagem: nenhum CRITICAL e nenhum achado em pacote do SO; 8 achados HIGH, todos em jars do próprio classpath do servidor (Jackson 2.18.10, guava 33.6.0-jre, snappy-java 1.1.10.4). Eles têm os IDs que a tabela de achados aceitos já tem para Spark e Hive, e são aceitos sob uma nova condição, H13 (só rede interna, nenhuma porta publicada, não roteado pelo gateway), na [página de compatibilidade](../reference/compatibility.md#achados-do-trivy-aceitos-nas-imagens-construidas). Trocar os jars exigiria novos pins.

## Decisão

1. **No-go como catálogo padrão da 2.0.** O Hive Metastore continua sendo o catálogo do Spark, do Trino, do Superset, do Airflow e dos testes.
2. **O profile `uc` fica no repositório como experimento**, desligado por padrão, documentado como experimental e testado por `tests/test_16_unity_catalog.py` quando está rodando.
3. **Motivos:**
   - O Trino, e portanto o Superset, não enxerga o UC. O caminho de SQL e BI do FlumenData é o Trino; um catálogo que só o Spark lê dividiria o lakehouse em dois.
   - Tabelas gerenciadas pelo catálogo só são legíveis pelo catálogo e só por engines que implementam o protocolo de commit do UC. Nesta stack, só o Spark.
   - As permissões do UC não são aplicadas onde os dados estão. Com uma chave S3 para toda a carga de trabalho, o catálogo é uma camada de nomes e metadados, não de controle de acesso.
   - A autorização exige uma integração que o FlumenData não tem (veja acima), e o servidor é um projeto jovem: 0.8.0, com uma imagem de servidor que ainda é publicada sobre uma base sem suporte.

## O que mudaria a resposta {#what-would-change-the-answer}

- O Trino (código aberto) lendo o UC, seja por um conector do UC, seja pelo endpoint Iceberg REST que o UC expõe, com tabelas Delta legíveis por esse caminho.
- O UC entregando credenciais restritas ao caminho de uma tabela num armazenamento compatível com S3, com o RustFS aplicando a restrição (um teste de session policy que passe).
- Uma forma documentada de rodar o servidor com autorização ligada, chave de assinatura estável e credenciais de serviço para os roles Spark, healthcheck e bootstrap, sem um provedor de identidade externo.
- Uma versão do UC que o projeto considere estável e uma imagem de servidor oficial sobre uma base com suporte.

## Caminho de migração se a resposta virar go

1. Manter o Hive Metastore rodando. Criar o catálogo com o profile `uc` e registrar nele as tabelas Delta existentes como tabelas *externas* no local atual (uma external location sobre `s3://lakehouse/warehouse/`), sem mover dados. As tabelas gerenciadas do UC são para dados novos: mover uma tabela existente significa `CREATE TABLE uc... AS SELECT`.
2. Mover os escritores (notebooks, Declarative Pipelines, tarefas do Airflow) para nomes de três níveis, um schema por vez, e definir `spark.sql.defaultCatalog` por último.
3. Apontar o Trino para o UC (veja o primeiro item acima) e mover os datasets do Superset junto.
4. Ligar a autorização do servidor e dar a cada role o seu token (Spark Connect, o gateway, o healthcheck).
5. Aposentar o Hive Metastore só quando nada mais ler dele. Até lá os dois catálogos descrevem os mesmos arquivos, e só uma engine escreve cada tabela.

## O que fica no repositório se a resposta é no-go (agora)

`images/unitycatalog/`, `conf/unitycatalog/`, `compose/uc.yaml`, o jar do conector UC na imagem do Spark (inerte até uma sessão declarar um catálogo), o alvo de bake `unitycatalog`, o banco e o role `unitycatalog` no init do PostgreSQL, os dois segredos em `scripts/gen-secrets.sh`, `scripts/uc-classpath.sh`, a entrada `uc` do CI agendado, a verificação 4b do `verify-build.sh` do Spark e `tests/test_16_unity_catalog.py`. Nada disso faz parte da stack padrão.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Unity Catalog como padrão agora | Trino e Superset não o leem; as permissões não são aplicadas no armazenamento; a autorização não está integrada |
| Rodar a imagem de servidor upstream | Alpine 3.20 sem suporte, uma árvore de código de 1,1 GB com cache de build, Java 17 |
| Vending com `static-key` | Entregaria a chave de carga de trabalho sem restrição a todo chamador da API |
| Polaris ou Lakekeeper (Iceberg REST) | Fora do escopo: mudaria o formato de tabela (Delta para Iceberg) e o ADR-003 |

## Consequências

Positivas:

- O lakehouse continua num só catálogo que toda engine lê, e o custo medido do UC é conhecido (limite de 1 GB, cerca de 0,4 GB em uso).
- O experimento é reproduzível: um profile, um módulo de testes, uma imagem fixada e escaneada.
- O conector não precisa de nenhum jar além dos que o Spark e o Delta já trazem.

Negativas:

- O profile `uc` é um custo de manutenção sem usuário padrão: os pins de jars, a imagem e o módulo de testes precisam ser mantidos em dia.
- O Spark registra o catálogo na sessão, não na configuração do cluster; todo cliente precisa declará-lo.
- Tabelas gerenciadas do UC não podem ser lidas pelo Trino, então ligar o profile não as coloca no caminho de SQL.
- O experimento condiciona upgrades do núcleo: a verificação 4b do `images/spark/verify-build.sh` faz o build da imagem Spark do núcleo falhar quando um upgrade do Delta muda a versão dos jars de cliente do UC e os pins do conector (`UNITYCATALOG_*`) não são atualizados na mesma mudança. O jar do conector faz parte de toda imagem Spark, e os jars do UC são escaneados e aceitos junto com ela.
- O bootstrap foge da convenção de one-shot do ADR-005 (veja "Desvio do ADR-005, decisão 4").

Gatilho de encerramento: se manter o `uc` em dia bloquear um upgrade do Spark ou do Delta, ou exigir uma aceitação do Trivy sem correção disponível, remova o profile com a lista de "O que fica no repositório se a resposta é no-go (agora)" em vez de carregá-lo.

## Implementação

- `images/unitycatalog/` (Dockerfile, flatten, entrypoint, healthcheck, bootstrap, verificação do build, `classpath-amd64.txt`, `classpath-arm64.txt`), `scripts/uc-classpath.sh` (ferramenta de manutenção, sem receita `just`), `conf/unitycatalog/`, `compose/uc.yaml`.
- `docker-bake.hcl` (alvo `unitycatalog`), `images/spark/` (jar do conector, verificação 4b do `verify-build.sh`), `conf/postgres/init-databases.sql`, `scripts/gen-secrets.sh`, `scripts/check-pins.sh`.
- `tests/test_16_unity_catalog.py`.
- [Matriz de compatibilidade](../reference/compatibility.md) para as versões e os achados aceitos.

## Referências

- Unity Catalog 0.8.0: <https://github.com/unitycatalog/unitycatalog/releases/tag/v0.8.0> e a documentação dele (configuração, autenticação, tabelas Delta)
- Delta Lake 4.5.0: <https://github.com/delta-io/delta/releases/tag/v4.5.0>
- [ADR-002](0002-hive-metastore-catalog.md), [ADR-003](0003-spark-delta-connect.md), [ADR-008](0008-remote-access.md)
- [Plano, seção 3](../roadmap/v2-plan.md)
