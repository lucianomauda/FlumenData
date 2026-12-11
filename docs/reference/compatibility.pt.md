# Matriz de compatibilidade

O FlumenData trava toda imagem, JAR, binário e ferramenta do host em `versions.env`, na raiz do repositório, e toda biblioteca Python no `uv.lock` da imagem ou ferramenta que a usa. Esta página explica quais dessas versões dependem umas das outras, por quê, e como atualizá-las sem quebrar a stack. Os valores foram resolvidos em 2026-12-11 (tarefa 0.3 do plano) a partir de fontes primárias: manifestos dos registries, POMs e checksums do Maven Central, notas de versão, bases de advisories e o conteúdo das próprias imagens travadas.

## Matriz

### Stack Spark

Estas entradas formam o grupo `spark-stack` do Renovate e mudam juntas, com duas exceções: a linha do Python pertence ao grupo `python`, e o JDBC do PostgreSQL fica sem grupo (ele vai na imagem do Spark, mas não está acoplado à versão do Spark).

| Componente | Versão (chave em `versions.env`) | Precisa casar com | Por quê |
|---|---|---|---|
| Imagem do Apache Spark | 4.2.1, Scala 2.13, Java 21 (Temurin 21.0.13.1+2), Ubuntu 22.04; Docker Official Image `library/spark`, variante sem Python (`SPARK_VERSION`, `SCALA_BINARY_VERSION`, `SPARK_IMAGE`) | sufixo `_4.2_2.13` dos artefatos do Delta e do Unity Catalog; `pyspark-client` | Conectores do Spark são compilados por versão menor do Spark e por versão binária do Scala |
| Hadoop (embutido no Spark) | 3.5.0 (`HADOOP_VERSION`) | `hadoop-aws` | Lido na própria imagem (`/opt/spark/jars/hadoop-client-api-3.5.0.jar`) e em `hadoop.version` do `spark-parent_2.13:4.2.1`. O Spark 4.2.0 e o 4.3.0 embutem o mesmo 3.5.0 |
| `hadoop-aws` | 3.5.0 (`HADOOP_AWS_*`) | exatamente `HADOOP_VERSION` | O S3A é compilado contra APIs internas do Hadoop; qualquer outra versão falha em tempo de execução (`NoSuchMethodError`, `ClassNotFoundException`). O build da imagem do Spark precisa falhar se elas divergirem (tarefa 1.5). A dependência `wildfly-openssl`, de escopo runtime, fica de fora de propósito, então `fs.s3a.ssl.channel.mode` precisa continuar `default_jsse`, o padrão do Hadoop 3.5.0 (definido explicitamente na configuração da tarefa 1.5) |
| `bundle` do AWS SDK v2 | 2.35.4 (`AWS_SDK_BUNDLE_*`) | `aws-java-sdk-v2.version` do `hadoop-project:3.5.0` | Dependência de compilação do `hadoop-aws` 3.5.0; o S3A é lançado e testado com este SDK. A propriedade `aws.java.sdk.v2.version` do próprio Spark também é 2.35.4 |
| `analyticsaccelerator-s3` | 1.3.1 (`ANALYTICS_ACCELERATOR_S3_*`) | `amazon-s3-analyticsaccelerator-s3.version` do `hadoop-project:3.5.0` | Dependência de compilação do `hadoop-aws` 3.5.0 (o `hadoop-aws` 3.4.1 não a tem); precisa estar no classpath junto com o `hadoop-aws` |
| Delta Lake `delta-spark_4.2_2.13`, `delta-storage`, `delta-kernel-api`, `delta-kernel-defaults`, `delta-kernel-unitycatalog` | 4.4.1 (`DELTA_*`) | versão menor 4.2 do Spark e Scala 2.13 (artefato `delta-spark_4.2_2.13`) | O Delta 4.4.1 é compilado para o Spark 4.2.0 (notas de versão; o POM declara `spark-sql_2.13:4.2.0`, provided). O 4.2.1 é uma versão de correção da mesma versão menor. Estes cinco jars, mais os jars das duas linhas abaixo, são as dependências de runtime do `delta-spark_4.2_2.13` que o Spark não traz |
| `unitycatalog-client`, `unitycatalog-hadoop` (dependências do Delta) | 0.6.0 (`DELTA_UNITYCATALOG_*`) | `delta-storage` 4.4.1 | Dependências de compilação do `delta-storage` 4.4.1. Substituídos pelos jars 0.7.0 quando o conector do Unity Catalog é ativado |
| `jackson-datatype-jdk8` | 2.21.2 (`JACKSON_DATATYPE_JDK8_*`) | Jackson embutido no Spark (`jackson-databind-2.21.2.jar`) | Exigido pelo `delta-kernel-api` e ausente do Spark. Módulos do Jackson precisam casar com o `jackson-databind`, então ele segue o Jackson do Spark em vez do 2.13.5 declarado pelo `delta-kernel-api` |
| JDBC do PostgreSQL (sem grupo) | 42.7.15 (`POSTGRES_JDBC_*`) | — | Última 42.7.x estável; vai nas imagens do Spark e do Hive Metastore |
| Python da imagem do Spark, o único (grupo `python`) | CPython 3.13.18 do python-build-standalone 20261210 (`PYTHON_VERSION`, `PYTHON_STANDALONE_*`) | versão menor de `PYTHON_VERSION` | Veja [Alinhamento da versão do Python](#alinhamento-da-versao-do-python) |
| `pyspark-client` (Python, em cada `uv.lock`) | 4.2.1 | exatamente `SPARK_VERSION` | Cliente e servidor do Spark Connect precisam ser da mesma versão do Spark; verificado no build da imagem |
| `delta-spark` (Python) | não adotado | — | O `delta-spark` 4.4.1 do PyPI exige a distribuição completa `pyspark>=4.0.1,<=4.2.0`, que instala o mesmo pacote de import `pyspark` que o `pyspark-client` (e exclui a 4.2.1), então os dois não podem ser travados juntos. Até as tarefas 1.5 e 2.1 decidirem sobre o Delta Connect, os clientes Python usam SQL para o Delta. Se a API `DeltaTable` for adotada, o lock precisa sobrescrever esse requisito (`override-dependencies` do uv) e o build precisa falhar se a distribuição completa `pyspark` for instalada |
| Conector do Unity Catalog `unitycatalog-spark_4.2_2.13` (+ `unitycatalog-client`, `unitycatalog-hadoop`) | 0.7.0 (`UNITYCATALOG_*`) | versão menor 4.2 do Spark; substitui o cliente UC 0.6.0 do Delta | Só para a prova de conceito da fase 5. O guia de Spark do UC 0.7.0 combina este conector com o `delta-spark_4.2_2.13` 4.4.0. O mesmo guia recomenda `hadoop-aws` 3.4.2 para o Spark 4.2.x, o que não se aplica aqui: o Spark 4.2.1 embute o Hadoop 3.5.0 |

### Demais serviços

| Componente | Versão (chave em `versions.env`) | Precisa casar com | Por quê |
|---|---|---|---|
| Hive Metastore | 4.2.1; a `HIVE_IMAGE` (`standalone-metastore-4.2.1`) é usada só como estágio de build (`HIVE_VERSION`, `HIVE_IMAGE`) | o próprio Hadoop 3.4.1, não o do Spark | A tarefa 1.4 constrói FROM `HIVE_RUNTIME_BASE_IMAGE` e copia `/opt/hive` e `/opt/hadoop` (Hadoop 3.4.1) da `HIVE_IMAGE`. O runtime da imagem oficial está defasado: camada base UBI 9 minimal 9.4 (2024-06-06), atualizada por `microdnf update` no build (2026-08-21) para RHEL 9.8, mas com Temurin JRE 21.0.3 e jars antigos (veja [Notas de segurança](#notas-de-seguranca-e-riscos-aceitos)) |
| Base de runtime do Hive Metastore | Eclipse Temurin JRE 21.0.13.1+2 sobre Ubuntu 24.04 (`HIVE_RUNTIME_BASE_IMAGE`) | Java 21, como a imagem que substitui | Runtime Java 21 atual; veja [Notas de escolha](#notas-de-escolha) |
| `hadoop-aws` do metastore | 3.4.1 (`HIVE_HADOOP_AWS_*`) | exatamente `HIVE_HADOOP_VERSION` | Já vem na `HIVE_IMAGE` em `/opt/hadoop/share/hadoop/tools/lib/` (idêntico byte a byte ao do Maven Central); não está no classpath padrão |
| `bundle` do AWS SDK v2 do metastore | 2.24.6 (`HIVE_AWS_SDK_BUNDLE_*`) | `aws-java-sdk-v2.version` do `hadoop-project:3.4.1` | A `HIVE_IMAGE` não traz o bundle do SDK; o S3A precisa dele para criar locations `s3a://` |
| Cliente Hive embutido no Spark | 2.3.10 (dentro da imagem do Spark) | API Thrift do HMS 4.2.1 | O Spark fala com o metastore pelo cliente embutido; `spark.sql.hive.metastore.jars=maven` é proibido pela regra 2 |
| Trino | 484 (`TRINO_IMAGE`) | API Thrift do HMS; tabelas Delta gravadas pelo Delta 4.4.1 | O Trino lê e grava as mesmas tabelas Delta pelo metastore; a imagem traz o próprio Java 25 |
| PostgreSQL | 18.7 sobre Debian 13 trixie (`POSTGRES_IMAGE`) | manter travada a versão do Debian entre atualizações de versão menor | Trocar a distribuição base troca a glibc, o que pode mudar a ordem de collation e exige reindexar índices de texto |
| RustFS | 1.0.7 (`RUSTFS_IMAGE`) | acesso S3A path-style, multipart, rename | ADR-001; a ser validado pelo teste de S3A da tarefa 1.2 |
| rclone (`storage-init`) | 1.76.1 (`S3_CLI_IMAGE`) | API S3 do RustFS | Criação one-shot dos buckets; veja [Notas de escolha](#notas-de-escolha) |
| Airflow | 3.4.0, imagem `slim` (só os providers `common-compat`, `common-io`, `common-sql`, `smtp` e `standard` pré-instalados), Python 3.13.18 (`AIRFLOW_VERSION`, `AIRFLOW_IMAGE`) | versão menor de `PYTHON_VERSION`; constraints oficiais `constraints-3.4.0/constraints-3.13.txt` como entrada do `uv lock` | As DAGs do Airflow executam código PySpark pelo Spark Connect. A imagem instala a partir do seu `uv.lock` com hashes, nunca da URL das constraints no build |
| Proxy do socket do Docker | wollomatic/socket-proxy 1.14.0 (`DOCKER_SOCKET_PROXY_IMAGE`) | caminhos da API do Docker Engine (`/v1.xx/...`) usados pelo `DockerOperator` | Permite que o Airflow inicie os containers do benchmark com uma allowlist mínima (tarefa 3.2) |
| Superset | 6.1.0, build lean sobre Python 3.12.14 (`SUPERSET_IMAGE`) | — | Fala com o Trino via SQLAlchemy e não executa PySpark, então fica fora da regra do Python |
| Caddy | 2.11.9 (`CADDY_IMAGE`) | — | Gateway com autenticação (profile `gateway`, tarefa 5.1) |
| Jupyter, bench runner, testes | `python:3.13.18-slim-trixie` (`PYTHON_SLIM_IMAGE`) | `PYTHON_VERSION` | Clientes do Spark Connect |
| `uv` | 0.13.14 (`UV_VERSION`, `UV_IMAGE`) | — | Copiado para as imagens com `COPY --from`; a mesma versão fora das imagens |
| Servidor do Unity Catalog | 0.7.0 (`UNITYCATALOG_IMAGE`) | conector 0.7.0 | Servidor e conector são lançados juntos |
| Ferramentas do host | Docker Engine 29.10.2-1, containerd.io 2.4.3-1, Buildx 0.39.1-1, Compose 5.8.1-1, `just` 1.59.0 (`DOCKER_CE_VERSION`, `CONTAINERD_IO_VERSION`, `DOCKER_BUILDX_PLUGIN_VERSION`, `DOCKER_COMPOSE_PLUGIN_VERSION`, `JUST_*`) | a mesma revisão apt no Ubuntu noble/resolute e no Debian bookworm/trixie, amd64 e arm64 | Instaladas e congeladas pelo `scripts/bootstrap-host.sh`; veja [Preparação do host](../getting-started/host-setup.md) |

### Notas de escolha

- **Imagem do Spark: `library/spark:4.2.1-scala2.13-java21-ubuntu`**, a Docker Official Image construída a partir do mesmo Dockerfile do `apache/spark-docker` que a `apache/spark` (`FROM eclipse-temurin:21-jammy`). Official Images são reconstruídas quando a base é atualizada: a `library/spark` foi reconstruída em 2026-11-30 com o Temurin 21.0.13.1+2, enquanto a `apache/spark:4.2.1` ainda traz o 21.0.13+9 de 2026-11-02, listado como afetado pelo [advisory do OpenJDK de 2026-11-17](https://openjdk.org/groups/vulnerability/advisories/2026-11-17). As duas imagens contêm os mesmos 323 jars do Spark. Esta variante não tem Python; ela mantém o `/opt/spark/python` da distribuição do Spark (`pyspark` e `lib/py4j-0.10.9.9-src.zip`), então a imagem do Spark do FlumenData só precisa acrescentar um interpretador. A variante `-python3-` acrescentaria o `python3` do Ubuntu 22.04 (3.10.12) e deixaria dois Pythons na imagem.
- **Base de runtime do Hive Metastore: `eclipse-temurin:21.0.13.1_2-jre-noble`** em vez da variante `ubi9-minimal` do mesmo JRE: mesma família de sistema da imagem do Spark (Ubuntu, apt) e menor (102 MB contra 121,5 MB comprimida, amd64). Ela tem `bash`, mas não tem `envsubst` (usado pelo `entrypoint.sh` do Hive) nem `ps`; a imagem oficial do Hive instala `gettext` e `procps` para eles, então a tarefa 1.4 instala `gettext-base` e `procps`. O entrypoint também lê `HIVE_VER`, então a imagem de runtime o define a partir de `HIVE_VERSION`. A base roda como root (uid 0): a tarefa 1.4 cria um usuário `hive` não root, faz o chown dos diretórios de dados e do warehouse, define o `USER` e remove os jars do Hadoop de que o metastore não precisa (por exemplo `avro-1.9.2`, netty 4.1.100).
- **PostgreSQL** usa a variante Debian (glibc) `18.7-trixie`, que tem o mesmo digest da tag padrão `18.7` e combina com as demais imagens baseadas em Debian. O Alpine usa musl, cujo suporte a locales é limitado, o que afeta as collations da libc.
- **RustFS** usa a variante padrão `1.0.7` (Alpine/musl, 139 MB comprimida), com o mesmo digest do `latest` upstream. Existe uma variante `1.0.7-glibc` (base Ubuntu 26.04, 199 MB) caso o build musl apresente algum problema.
- **Superset** usa `6.1.0-py312`. As tags `6.1.0` e `6.1.0-lean` são o mesmo build lean sobre Python 3.10.21, que chegou ao fim de vida em outubro de 2026; o preset `py312` constrói o mesmo target `lean` sobre Python 3.12.14.
- **Proxy do socket do Docker: `wollomatic/socket-proxy` 1.14.0** em vez de `tecnativa/docker-socket-proxy`. O wollomatic libera cada método HTTP por uma regex própria sobre os caminhos da API, restringe quais clientes podem se conectar (`-allowfrom`) e quais diretórios do host podem ser montados (`-allowbindmountfrom`), roda como usuário 65534 numa imagem de 6 MB e tem releases assinadas com cosign (da 1.13.0 à 1.14.0 entre agosto e novembro de 2026). O Tecnativa libera seções inteiras da API, e uma única chave global `POST` abre todas as operações de escrita nelas; ele não restringe bind mounts, sua imagem roda como root e sua release mais recente no GitHub (v0.6.0, 2026-11-17) não tem imagem publicada (a tag de imagem mais nova é a v0.5.0).
- **CLI S3 do `storage-init`: `rclone/rclone` 1.76.1** em vez de `amazon/aws-cli` 2.43.7. O rclone tem 34 MB comprimido contra 147 MB, é multi-arquitetura, tem um backend S3 mantido ativamente com o provider genérico `Other` para servidores compatíveis com S3 e pode ser configurado só com variáveis de ambiente `RCLONE_CONFIG_<REMOTE>_*`, então o job one-shot não precisa de arquivo de configuração.
- **Unity Catalog** continua na 0.7.0 (ADR-002). A **0.8.0** (GA em 2026-12-10) é a candidata a reavaliar na tarefa 5.3: ela é compilada contra o Delta 4.4.1 (o build da 0.7.0 usa o 4.3.1), acrescenta storage compatível com S3 (as notas de versão citam MinIO, Vast, Ceph e RustFS) com credenciais escopadas via STS ou estáticas, acrescenta um conector para o Spark 4.3, e a imagem do servidor tem 920 MB comprimida contra 2,76 GB da 0.7.0.
- **`tpchgen-cli`** é uma wheel Python, então fica travado (com hashes) no `uv.lock` da imagem do bench, sua fonte única, e não está em `versions.env`. Na resolução, a release mais nova era a 4.0.0 de [`datafusion-contrib/tpcgen-rs`](https://github.com/datafusion-contrib/tpcgen-rs) (uma organização da comunidade DataFusion, não um projeto Apache), distribuída pelo crates.io e como wheels binárias no PyPI, sem binários na release do GitHub. Desde a 4.0.0, `tpcgen-cli tpch` é o novo nome do mesmo gerador; `tpchgen-cli` continua existindo por compatibilidade.

## Alinhamento da versão do Python

**Regra:** todo lugar que executa código PySpark usa a mesma versão menor do Python, `PYTHON_VERSION`: os workers Python do Spark (executores e o servidor Spark Connect), o Jupyter, o bench runner, o container de testes e o Airflow. O PySpark se recusa a executar UDFs Python quando cliente e workers usam versões menores diferentes (`PYTHON_VERSION_MISMATCH`).

O Superset fica fora desta regra de propósito: ele nunca executa PySpark (consulta o Trino via SQLAlchemy), então o Python dele (3.12.14 na `6.1.0-py312`) não precisa casar com `PYTHON_VERSION`.

**Por que a imagem base do Spark não tem Python.** As imagens oficiais `-python3-` do Spark 4.2.1 instalam o `python3` do Ubuntu 22.04, que é o Python **3.10.12** (`python3.10 3.10.12-1~22.04.18`, lido no banco do dpkg da `apache/spark:4.2.1-scala2.13-java21-python3-ubuntu`). O Python 3.10 chegou ao fim de vida em outubro de 2026, a última imagem `python:3.10` é a 3.10.22 e o Airflow 3.4.0 exige Python >= 3.11 (imagens só para 3.11 a 3.14). Alinhar em 3.10 é, portanto, impossível. O `SPARK_IMAGE` é a variante sem Python: nenhuma camada contém pacote ou binário `python3` (verificado em amd64 e arm64; nenhum dos 174 pacotes do banco do dpkg é um pacote Python), enquanto o `/opt/spark/python` com `pyspark` e py4j está presente.

**O que é usado no lugar:** Python **3.13.18** em todo lugar:

| Onde | Como |
|---|---|
| Imagem do Spark (tarefa 1.5) | CPython 3.13.18 da release `PYTHON_STANDALONE_RELEASE` do python-build-standalone, adicionado com `ADD --checksum` (`PYTHON_STANDALONE_SHA256_*`) e definido como `PYSPARK_PYTHON`; é o único Python da imagem. Esses builds exigem glibc 2.17 ou mais nova, então rodam sobre a base Ubuntu 22.04. As bibliotecas dos executores (pandas, pyarrow, numpy) são instaladas nele a partir de um `uv.lock` |
| Jupyter, bench, testes | `PYTHON_SLIM_IMAGE` = `python:3.13.18-slim-trixie` |
| Airflow | `AIRFLOW_IMAGE` = `apache/airflow:slim-3.4.0-python3.13` (Python 3.13.18 dentro) |

A 3.13 é suportada pelo PySpark 4.2.1 (3.10 a 3.14), pelo Airflow 3.4.0 (sua imagem padrão usa 3.13) e pelas engines do benchmark, e recebe correções de segurança até outubro de 2029. Toda imagem que traz o `pyspark-client`, e a imagem do Spark, que traz o próprio PySpark, precisa verificar no build que `sys.version_info[:2]` é igual à versão principal e à versão menor de `PYTHON_VERSION`.

## Por que ainda não o Spark 4.3

O Spark 4.3.0 já foi lançado, mas o resto da stack ainda não está pronto para ele (verificado em 2026-12-11):

- **Delta Lake:** nenhuma versão estável suporta o Spark 4.3. A versão estável mais nova, 4.4.1, é compilada para o Spark 4.2.0, 4.1.0 e 4.0.1. O Delta 4.5.0 existe só como a tag `v4.5.0rc1`, e o Maven Central não tem o artefato `delta-spark_4.3_2.13`.
- **Unity Catalog:** o conector para o Spark 4.3 só apareceu no UC 0.8.0 (2026-12-10), cujas notas de versão mandam usar o Delta Lake 4.5.0 para tabelas Delta no Spark 4.3 "assim que for lançado".

A atualização será menor do que parece: o Spark 4.3.0 embute o mesmo Hadoop 3.5.0 e o mesmo AWS SDK 2.35.4 (`spark-parent_2.13:4.3.0`), então os jars do S3A continuam os mesmos. Ela está no backlog: imagem do Spark 4.3.x, `delta-spark_4.3_2.13` 4.5.x, conector UC `_4.3_2.13` (exige UC >= 0.8.0, veja a tarefa 5.3) e `pyspark-client` 4.3.x, quando o Delta 4.5 for estável.

## Procedimento de atualização

O Renovate abre pull requests contra o `versions.env` e os arquivos `uv.lock`. Entradas relacionadas ficam agrupadas para nunca mudarem sozinhas:

| Grupo do Renovate | Entradas |
|---|---|
| `spark-stack` | `SPARK_*`, `SCALA_BINARY_VERSION`, `HADOOP_VERSION`, `HADOOP_AWS_*`, `AWS_SDK_BUNDLE_*`, `ANALYTICS_ACCELERATOR_S3_*`, `DELTA_*`, `JACKSON_DATATYPE_JDK8_*`, `UNITYCATALOG_*`, além do `pyspark-client` em todo `uv.lock` (e do `delta-spark`, só se for adotado) |
| `hive-stack` | `HIVE_*` (`HIVE_IMAGE`, `HIVE_RUNTIME_BASE_IMAGE`, `HIVE_HADOOP_*`, `HIVE_AWS_SDK_BUNDLE_*`) |
| `python` | `PYTHON_VERSION`, `PYTHON_SLIM_IMAGE`, `PYTHON_STANDALONE_*`, o sufixo de Python do `AIRFLOW_IMAGE` |
| sem grupo | todo o resto: `POSTGRES_JDBC_*`, ferramentas do host, `UV_*` e as demais imagens de serviços |

Requisito para a tarefa 1.8: o `renovate.json` restringe o grupo `python` a atualizações de patch dentro do sufixo atual (`3.13.x-slim-trixie`, `-python3.13`; por exemplo com `allowedVersions` ou `matchUpdateTypes`), então uma atualização de versão menor do Python (por exemplo de 3.13 para 3.14) é uma mudança manual em todo o grupo, e as verificações de build falham se alguma imagem divergir.

As ferramentas usadas nos passos abaixo chegam mais adiante no plano: o `docker-bake.hcl` com as primeiras imagens nas tarefas 1.4–1.5, os smoke tests e o `just test` na tarefa 1.7 (o esqueleto do `justfile` e do `compose.yaml` na tarefa 1.1), o `renovate.json` e o CI na tarefa 1.8.

Passos para uma mudança no `spark-stack`:

1. O Renovate abre um único pull request para o grupo. Nada nele é integrado isoladamente.
2. O `version-researcher` refaz a cadeia a partir de fontes primárias: a versão do Hadoop pelos jars da nova imagem do Spark e pelo `spark-parent`; o `hadoop-aws` e suas dependências de compilação (bundle do SDK, analytics accelerator) pelo `hadoop-project`; o artefato `delta-spark_<versão-menor-do-spark>_2.13` e a versão do Spark no seu POM; as dependências de runtime do Delta contra o `jars/` da imagem; o conector UC; as versões do Python. Ele atualiza todos os checksums e digests e esta página.
3. O `docker buildx bake` reconstrói as imagens. O build da imagem do Spark falha se o `hadoop-aws` divergir do Hadoop embutido, e toda imagem que traz o `pyspark-client`, e a imagem do Spark, falha se o `pyspark-client` divergir de `SPARK_VERSION` ou se a versão menor do Python divergir de `PYTHON_VERSION`.
4. O CI sobe o core com `docker compose up --wait` e roda os smoke tests (`just test`), com e sem o profile `scale`: leitura e escrita S3A no RustFS, create, insert, update e time travel no Delta, catálogo do metastore, executores distribuídos.
5. O pull request só é integrado quando os smoke tests passam. Atualizações de patch seguem o mesmo caminho; uma nova versão menor do Spark exige também que o `delta-spark_<versão-menor>_2.13` e o conector UC correspondentes existam como versões estáveis.

## Notas de segurança e riscos aceitos

Advisories conhecidos nos componentes travados e o que é feito a respeito (dados de advisories do [OSV](https://osv.dev/) e da GitHub Advisory Database, consultados em 2026-12-11).

| Item | Advisories | Decisão | Responsável |
|---|---|---|---|
| Runtime Java da imagem do Spark | A `apache/spark:4.2.1` traz o Temurin 21.0.13+9, afetado pelo [advisory do OpenJDK de 2026-11-17](https://openjdk.org/groups/vulnerability/advisories/2026-11-17) (por exemplo CVE-2026-114938, hotspot/compiler, CVSS 8.1, Java 17/21/25/27) | Resolvido: o `SPARK_IMAGE` é a `library/spark`, reconstruída com o Temurin 21.0.13.1+2, ou seja, OpenJDK 21.0.13.1 (2026-11-17) | tarefa 0.3 (concluída) |
| Jackson 2.21.2, netty 4.2.13.Final e snappy-java 1.1.10.8 embutidos no Spark | `jackson-databind` 2.21.2: 16 advisories, 5 altos (por exemplo [GHSA-j3rv-43j4-c7qm](https://github.com/advisories/GHSA-j3rv-43j4-c7qm), [GHSA-cxp5-3px4-pw24](https://github.com/advisories/GHSA-cxp5-3px4-pw24)); `jackson-core` 2.21.2: 3 altos (por exemplo [GHSA-p6pp-m3f8-5c89](https://github.com/advisories/GHSA-p6pp-m3f8-5c89)); todos corrigidos na 2.21.7. netty 4.2.13: crítico [GHSA-c4c3-7fpv-j4q5](https://github.com/advisories/GHSA-c4c3-7fpv-j4q5) (corrigido na 4.2.17) e altos em `codec-http`, `codec-http2`, `codec-compression`, `handler`. snappy-java 1.1.10.8: [GHSA-gwq9-9ffj-mvrv](https://github.com/advisories/GHSA-gwq9-9ffj-mvrv), [GHSA-q233-g92q-qxp6](https://github.com/advisories/GHSA-q233-g92q-qxp6) (corrigidos na 1.1.10.9) | Aceito: são jars do próprio Spark, e substituí-los diverge da distribuição testada. A tarefa 1.5 pode avaliar uma sobrescrita do Jackson para o patch 2.21.7, travada por checksum (levando o `jackson-datatype-jdk8` junto), mantida só se os smoke tests passarem | tarefa 1.5 |
| netty relocado dentro dos bundles do AWS SDK | O SDK 2.35.4 embute o netty 4.1.126.Final e o SDK 2.24.6 o 4.1.100.Final (`netty.version` do `aws-sdk-java-pom`); por exemplo o [GHSA-57rv-r2g8-2cj3](https://github.com/advisories/GHSA-57rv-r2g8-2cj3), do lado do cliente (dessincronização de respostas no `HttpClientCodec`, alto), corrigido na 4.1.133.Final | Aceito: o S3A só fala com o endpoint interno do RustFS | tarefas 1.4, 1.5 |
| Jars e runtime do Hive Metastore | `libthrift` 0.16.0: 4 altos (por exemplo [GHSA-6h9h-5c4r-fqgf](https://github.com/advisories/GHSA-6h9h-5c4r-fqgf), [GHSA-8wv5-x4w7-5gww](https://github.com/advisories/GHSA-8wv5-x4w7-5gww)); jetty 9.4.57 e 9.4.53: [GHSA-355h-qmc2-wpwf](https://github.com/advisories/GHSA-355h-qmc2-wpwf); `log4j-core` 2.24.3: 5 moderados (por exemplo [GHSA-6hg6-v5c8-fphq](https://github.com/advisories/GHSA-6hg6-v5c8-fphq)); netty 4.1.100.Final; `jackson-databind` 2.12.7.1 e 2.16.1; `avro` 1.9.2 nas bibliotecas do Hadoop: crítico [GHSA-r7pg-v2c8-mfg3](https://github.com/advisories/GHSA-r7pg-v2c8-mfg3) (CVE-2024-47561). JRE 21.0.3 | JRE substituído pela `HIVE_RUNTIME_BASE_IMAGE`. Jars aceitos, mitigados por nunca publicar a porta 9083 e manter o metastore numa rede só interna | tarefa 1.4 |
| Imagens do servidor do Unity Catalog | A 0.7.0 e a 0.8.0 rodam sobre o Alpine 3.20.9, cujo suporte [terminou em 2026-04-01](https://alpinelinux.org/releases/), com Java 17.0.18 (Corretto 17.0.18.9.1 na 0.7.0, um runtime 17.0.18 gerado com jlink na 0.8.0), na faixa do advisory do OpenJDK de 2026-11-17 | Não usadas antes da fase 5; a prova de conceito reconstrói o servidor sobre uma base Temurin travada | tarefa 5.3 |
| Padrões do RustFS | A imagem define `RUSTFS_CONSOLE_CORS_ALLOWED_ORIGINS=*` ([Dockerfile](https://github.com/rustfs/rustfs/blob/1.0.7/Dockerfile)); o build padrão inclui servidores FTPS e WebDAV ([README](https://github.com/rustfs/rustfs/blob/1.0.7/README.md)) | Definir CORS com origens explícitas; manter desligados os listeners de protocolos alternativos; publicar só as portas S3 e do console | tarefa 1.2 |
| Imagens que rodam como root | As imagens `caddy` e `rclone` não definem usuário | Rodá-las com usuário não root | tarefas 1.2, 5.1 |
| Proxy do socket do Docker | Advisory passado [GHSA-c7vj-4cqh-8cv9](https://github.com/wollomatic/socket-proxy/security/advisories/GHSA-c7vj-4cqh-8cv9) (`-allowbindmountfrom` não restringia toda origem de bind mount; 1.8.0 a 1.12.3, corrigido na 1.13.0; a 1.14.0 travada não é afetada) | Testes negativos: um bind mount fora do caminho permitido e `Privileged: true` precisam ser rejeitados; o CI verifica a assinatura cosign | tarefas 3.2, 1.8 |
| Idade da imagem do Superset | A `6.1.0-py312` foi reconstruída pela última vez em 2026-09-21; a 7.0 ainda é release candidate (`7.0.0rc3`) | Escanear a imagem; acompanhar o GA da 7.0 | tarefa 2.4 |
| Varredura de imagens | — | Varredura de vulnerabilidades de toda imagem travada e construída no CI | tarefa 1.8 |

## Status da verificação

### A. Verificado com Docker (fechou a tarefa 0.3)

Tudo verificado em 2026-12-11 com Docker Engine 29.10.2, Compose 5.8.1 e Buildx 0.39.1, baixando só pelos digests do `versions.env` (`docker pull <repo>:<tag>@sha256:<digest>`) e rodando containers descartáveis (`docker run --rm`):

1. O `docker buildx imagetools inspect` confere o digest travado das 14 entradas `*_IMAGE`, e cada uma lista linux/amd64 e linux/arm64.
2. `SPARK_IMAGE`: `java -version` informa `Temurin-21.0.13.1+2`; o `/opt/spark/jars` contém `hadoop-client-api-3.5.0.jar` e o `/opt/spark/RELEASE` diz "Spark 4.2.1 ... built for Hadoop 3.5.0"; o `command -v` não encontra `python`, `python3` nem `python3.x`, não existe arquivo chamado `python*` e o `dpkg -l` não lista pacote Python; o `/opt/spark/python` contém `pyspark/` e `lib/py4j-0.10.9.9-src.zip`, além de `lib/pyspark.zip`.
3. `HIVE_RUNTIME_BASE_IMAGE`: `java -version` informa `Temurin-21.0.13.1+2` sobre Ubuntu 24.04.5 LTS; o `bash` está presente, `envsubst` e `ps` não (a tarefa 1.4 os instala); a imagem roda como root (a tarefa 1.4 define um usuário `hive` não root).
4. `python --version` é 3.13.18 na `PYTHON_SLIM_IMAGE` e na `AIRFLOW_IMAGE` (onde `airflow version` é 3.4.0).
5. `SUPERSET_IMAGE`: Python 3.12.14 em `/app/.venv`; é o target de build `lean`: seus 160 pacotes não incluem nada do que o target `dev` acrescenta no Dockerfile da 6.1.0 (`requirements/development.txt`, o extra `postgres`, `mysqlclient`), por exemplo sem `psycopg2`, `mysqlclient` ou `pytest`. A tarefa 2.4 acrescenta os drivers do PostgreSQL e do Trino.

### B. Verificado quando a stack existir

1. O CPython 3.13.18 é o único Python da imagem do Spark já construída, funciona como `PYSPARK_PYTHON`, e uma UDF Python via Spark Connect informa 3.13 nos workers (tarefas 1.5, 1.7).
2. O conjunto de jars do Delta 4.4.1: uma sessão com `DeltaSparkSessionExtension` e `DeltaCatalog` sobe sem classes faltando (jars do kernel e do cliente UC), e create, insert, update e time travel funcionam; o `jackson-datatype-jdk8` 2.21.2 funciona com o Jackson 2.21.2 do Spark (tarefas 1.5, 1.7).
3. S3A com `hadoop-aws` 3.5.0, SDK 2.35.4 e analytics accelerator 1.3.1 contra o RustFS 1.0.7: acesso path-style, upload multipart, rename de diretório e os checksums de requisição padrão do SDK (tarefa 1.2).
4. O `rclone mkdir` cria os buckets no RustFS com provider `Other` e acesso path-style (tarefa 1.2).
5. O cliente Hive 2.3.10 embutido no Spark contra o Hive Metastore 4.2.1 (`SHOW DATABASES`, `CREATE TABLE`), e o metastore criando locations `s3a://` com `hadoop-aws` 3.4.1 e o bundle do SDK 2.24.6 no classpath, sobre o runtime reconstruído (tarefa 1.4).
6. O Trino 484 lê e grava as tabelas Delta criadas pelo Delta 4.4.1 pelo metastore (tarefa 2.3).
7. As constraints do Airflow 3.4.0 para Python 3.13 resolvem junto com o `pyspark-client` 4.2.1 e o provider Docker (tarefa 3.1; só `uv lock`, sem precisar de Docker).
8. Se a API `DeltaTable` for adotada, a sobrescrita do `delta-spark` resolve junto com o `pyspark-client` 4.2.1 sem instalar a distribuição completa `pyspark` (tarefas 1.5, 2.1; só `uv lock`, sem precisar de Docker).
9. Uma allowlist do wollomatic suficiente para o `DockerOperator` (criar, iniciar e aguardar containers, ler os logs e removê-los) e nada além disso (tarefa 3.2).
10. O `tpchgen-cli` gera arquivos Parquet idênticos byte a byte a cada execução (tarefa 4.1).

### C. Decisões e revisões em aberto

1. O Delta Connect (`delta-connect-server_4.2_2.13`) não está travado: SQL sobre tabelas Delta funciona pelo Spark Connect sem ele, mas a API Python `DeltaTable` pelo Spark Connect precisa dele, e suas dependências acrescentam jars de protobuf 3.24.4 e gRPC 1.62.2 sem shading (tarefas 1.5, 2.1).
2. Unity Catalog 0.7.0 ou 0.8.0, e o restante das dependências de runtime do conector (`jackson-dataformat-xml` 2.21.7, `woodstox-core` 7.1.1, `stax2-api` 4.2.2, `antlr4` 4.13.1, `org.abego.treelayout.core` 1.0.3, `jackson-databind-nullable` 0.2.11) (tarefa 5.3).
3. Tamanho das imagens: o bundle do AWS SDK acrescenta 686 MB à imagem do Spark e 558 MB à do metastore; medir os tamanhos finais nas tarefas 1.4 e 1.5.
4. Os riscos aceitos em [Notas de segurança e riscos aceitos](#notas-de-seguranca-e-riscos-aceitos), revistos na revisão de segurança completa (tarefa 5.2).

## Fontes

As fontes de cada entrada estão nos comentários do `versions.env`. Referências principais:

- Spark: [Docker Official Image `spark`](https://hub.docker.com/_/spark), [Dockerfile do `apache/spark-docker`](https://github.com/apache/spark-docker/blob/master/4.2.1/scala2.13-java21-ubuntu/Dockerfile), [POM do `spark-parent_2.13:4.2.1`](https://repo1.maven.org/maven2/org/apache/spark/spark-parent_2.13/4.2.1/spark-parent_2.13-4.2.1.pom)
- Hadoop: [POM do `hadoop-project:3.5.0`](https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-project/3.5.0/hadoop-project-3.5.0.pom), [POM do `hadoop-project:3.4.1`](https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-project/3.4.1/hadoop-project-3.4.1.pom)
- Delta: [release 4.4.1](https://github.com/delta-io/delta/releases/tag/v4.4.1); Unity Catalog: [release 0.7.0](https://github.com/unitycatalog/unitycatalog/releases/tag/v0.7.0), [release 0.8.0](https://github.com/unitycatalog/unitycatalog/releases/tag/v0.8.0)
- Python: [PySpark 4.2.1](https://pypi.org/project/pyspark/4.2.1/), [Airflow 3.4.0](https://pypi.org/project/apache-airflow/3.4.0/), [`delta-spark` 4.4.1](https://pypi.org/project/delta-spark/4.4.1/), [python-build-standalone 20261210](https://github.com/astral-sh/python-build-standalone/releases/tag/20261210)
- Java: [advisory do OpenJDK de 2026-11-17](https://openjdk.org/groups/vulnerability/advisories/2026-11-17), [Docker Official Image `eclipse-temurin`](https://hub.docker.com/_/eclipse-temurin)
