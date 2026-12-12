# Matriz de compatibilidade

O FlumenData trava toda imagem, JAR, binário e ferramenta do host em `versions.env`, na raiz do repositório, e toda biblioteca Python no `uv.lock` da imagem ou ferramenta que a usa. Esta página explica quais dessas versões dependem umas das outras, por quê, e como atualizá-las sem quebrar a stack. Os valores foram resolvidos em 2026-12-11 (tarefa 0.3 do plano) a partir de fontes primárias: manifestos dos registries, POMs e checksums do Maven Central, notas de versão, bases de advisories e o conteúdo das próprias imagens travadas.

## Matriz

### Stack Spark

Estas entradas formam o grupo `spark-stack` do Renovate e mudam juntas, com três exceções: a linha do Python pertence ao grupo `python`; o JDBC do PostgreSQL fica sem grupo (ele vai na imagem do Spark, mas não está acoplado à versão do Spark); e as bibliotecas dos executores (numpy, pandas, pyarrow) no `uv.lock` da imagem do Spark também ficam sem grupo (veja os grupos do Renovate em [Procedimento de atualização](#procedimento-de-atualizacao)).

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
| Bibliotecas Python dos executores na imagem do Spark (`images/spark/uv.lock`) | numpy 2.5.5, pandas 2.3.3, pyarrow 26.0.1 (com o `pyspark-client` 4.2.1 no mesmo lock) | `pandas<3`; `pyspark-client` exatamente `SPARK_VERSION` | O `pandas` fica abaixo da 3: o próprio PySpark 4.2.1 avisa `PySpark does not yet fully support pandas >= 3.0.0. It is recommended to use pandas < 3.0.0 for now.` (`pyspark/sql/pandas/utils.py` no [sdist do `pyspark-client` 4.2.1](https://pypi.org/project/pyspark-client/4.2.1/)). O `pyspark-client` é travado só para que suas dependências resolvam juntas e o build confira a versão contra `SPARK_VERSION`; ele não é instalado, porque a imagem já traz o PySpark em `/opt/spark/python` e uma segunda cópia o sobreporia. Lido da imagem construída: Python 3.13.18, numpy 2.5.5, pandas 2.3.3, pyarrow 26.0.1 |
| `delta-spark` (Python) | não adotado | — | O `delta-spark` 4.4.1 do PyPI exige a distribuição completa `pyspark>=4.0.1,<=4.2.0`, que instala o mesmo pacote de import `pyspark` que o `pyspark-client` (e exclui a 4.2.1), então os dois não podem ser travados juntos. Decidido na tarefa 1.5: o Delta Connect não é adotado e os clientes Python usam SQL para o Delta (`MERGE INTO`, `DESCRIBE HISTORY`, `RESTORE`, `OPTIMIZE`, `VACUUM`, `VERSION AS OF`); a API `DeltaTable` está no backlog. Se um dia for adotada, o lock precisa sobrescrever esse requisito (`override-dependencies` do uv) e o build precisa falhar se a distribuição completa `pyspark` for instalada |
| Conector do Unity Catalog `unitycatalog-spark_4.2_2.13` (+ `unitycatalog-client`, `unitycatalog-hadoop`) | 0.7.0 (`UNITYCATALOG_*`) | versão menor 4.2 do Spark; substitui o cliente UC 0.6.0 do Delta | Só para a prova de conceito da fase 5. O guia de Spark do UC 0.7.0 combina este conector com o `delta-spark_4.2_2.13` 4.4.0. O mesmo guia recomenda `hadoop-aws` 3.4.2 para o Spark 4.2.x, o que não se aplica aqui: o Spark 4.2.1 embute o Hadoop 3.5.0 |

### Demais serviços

| Componente | Versão (chave em `versions.env`) | Precisa casar com | Por quê |
|---|---|---|---|
| Hive Metastore | 4.2.1; a `HIVE_IMAGE` (`standalone-metastore-4.2.1`) é usada só como estágio de build (`HIVE_VERSION`, `HIVE_IMAGE`) | o próprio Hadoop 3.4.1, não o do Spark | O servlet do catálogo REST do Iceberg da imagem oficial está **desativado** (`metastore.catalog.servlet.port=-1` no `metastore-site.xml`, com a factory do servlet de catálogo apontada para o servlet de propriedades, o otimizador de compactação só Acid e a lista de tarefas de housekeeping sem o serviço do Iceberg; veja [Fatos sobre as imagens construídas](#fatos-sobre-as-imagens-construidas-tarefas-14-e-15)) e o handler do Iceberg e os jars do catálogo REST são podados da imagem (nenhum em `/opt/hive/lib`); o metastore fala só Thrift binário. Reativar o catálogo REST exige restaurar os jars e colocá-lo atrás do gateway autenticado (condição H6 abaixo). A tarefa 1.4 constrói FROM `HIVE_RUNTIME_BASE_IMAGE` e copia `/opt/hive` e `/opt/hadoop` (Hadoop 3.4.1) da `HIVE_IMAGE`. O runtime da imagem oficial está defasado: camada base UBI 9 minimal 9.4 (2024-06-06), atualizada por `microdnf update` no build (2026-08-21) para RHEL 9.8, mas com Temurin JRE 21.0.3 e jars antigos (veja [Notas de segurança](#notas-de-seguranca-e-riscos-aceitos)) |
| Base de runtime do Hive Metastore | Eclipse Temurin JRE 21.0.13.1+2 sobre Ubuntu 24.04 (`HIVE_RUNTIME_BASE_IMAGE`) | Java 21, como a imagem que substitui | Runtime Java 21 atual; veja [Notas de escolha](#notas-de-escolha) |
| `hadoop-aws` do metastore | 3.4.1 (`HIVE_HADOOP_AWS_*`) | exatamente `HIVE_HADOOP_VERSION` | Já vem na `HIVE_IMAGE` em `/opt/hadoop/share/hadoop/tools/lib/` (idêntico byte a byte ao do Maven Central); não está no classpath padrão |
| `bundle` do AWS SDK v2 do metastore | 2.24.6 (`HIVE_AWS_SDK_BUNDLE_*`) | `aws-java-sdk-v2.version` do `hadoop-project:3.4.1` | A `HIVE_IMAGE` não traz o bundle do SDK; o S3A precisa dele para criar locations `s3a://` |
| Cliente Hive do Spark, embutido na imagem do Spark | jars do cliente Hive 4.2.1 (147 jars, 113 MB em disco) copiados, podados, do estágio `HIVE_IMAGE` travado para `/opt/hive-metastore-client`; `spark.sql.hive.metastore.version 4.1`, `spark.sql.hive.metastore.jars path`, `spark.sql.hive.metastore.jars.path file:///opt/hive-metastore-client/*.jar` (`SPARK_HIVE_METASTORE_SHIM`, `HIVE_VERSION`, `HIVE_IMAGE`) | API Thrift do HMS 4.2.1; o shim `4.1` precisa existir no Spark | O shim é um valor travado: o `spark-hive_2.13-4.2.1.jar` da imagem do Spark contém `org/apache/spark/sql/hive/client/Shim_v4_1.class`, e ele precisa andar junto com os grupos `spark-stack` e `hive-stack` (o build da imagem do Spark o verifica). O cliente Hive embutido no Spark (2.3.10, `builtin`) não consegue ler tabelas do HMS 4.2.1: `get_table` falha com `Invalid method name: 'get_table'` (o servidor 4.x removeu as chamadas Thrift legadas), embora `CREATE DATABASE` funcione. A [documentação do Spark](https://spark.apache.org/docs/4.2.1/sql-data-sources-hive-tables.html) lista as versões de metastore 2.0.0 a 2.3.10, 3.0.0 a 3.1.3 e 4.0.0 a 4.1.0, então a 4.1 é o shim mais novo do Spark 4.2; ela diz que os jars de `path` "devem ter a mesma versão" de `spark.sql.hive.metastore.version`, e aqui são 4.2.1 sob o shim 4.1 (veja [Notas de segurança](#notas-de-seguranca-e-riscos-aceitos)). `jars=maven` é proibido pela regra 2 e `builtin` não funciona, daí o `path`. O Spark e os jars do cliente Hive vêm de imagens travadas, então o cliente anda com o `HIVE_IMAGE` (grupo `hive-stack`) |
| Trino | 484 (`TRINO_IMAGE`) | API Thrift do HMS; tabelas Delta gravadas pelo Delta 4.4.1 | O Trino lê e grava as mesmas tabelas Delta pelo metastore; a imagem traz o próprio Java 25 |
| PostgreSQL | 18.7 sobre Debian 13 trixie (`POSTGRES_IMAGE`) | manter travada a versão do Debian entre atualizações de versão menor | Trocar a distribuição base troca a glibc, o que pode mudar a ordem de collation e exige reindexar índices de texto |
| RustFS | 1.0.7 (`RUSTFS_IMAGE`), com a CLI `rc` 0.1.38 (pré-1.0) que vem na imagem | acesso S3A path-style, multipart, rename; comandos do `rc` usados pelo `storage-init` | ADR-001; a ser validado pelo teste de S3A da tarefa 1.2. O `storage-init` depende do `rc` para criar os buckets e o usuário e a policy de menor privilégio da carga de trabalho (`rc bucket create --ignore-existing`, `rc admin policy create`, `rc admin user add`, `rc admin policy attach`); o `rc` é pré-1.0, então seus comandos podem mudar entre releases. **Toda atualização do `RUSTFS_IMAGE` precisa retestar o `storage-init`** (buckets, usuário, policy) |
| rclone | 1.76.1 (`S3_CLI_IMAGE`) | API S3 do RustFS | Não é usado pelo Compose: o `storage-init` usa a CLI `rc` que vem no `RUSTFS_IMAGE` (veja a linha do RustFS). Fica travado só para dois candidatos a consumidor: os smoke tests da tarefa 1.7 e o procedimento de sincronização MinIO para RustFS da tarefa 1.9. Se nenhum deles o adotar, a entrada é removida no fim da fase 1. Veja [Notas de escolha](#notas-de-escolha) |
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
- **Base de runtime do Hive Metastore: `eclipse-temurin:21.0.13.1_2-jre-noble`** em vez da variante `ubi9-minimal` do mesmo JRE: mesma família de sistema da imagem do Spark (Ubuntu, apt) e menor (102 MB contra 121,5 MB comprimida, amd64). Ela tem `bash` e `/usr/bin/ps`, e a imagem não instala pacotes apt novos (só atualiza `libc6`, `libc-bin` e `locales` a partir do `UBUNTU_SNAPSHOT`). O `envsubst` (usado pelo entrypoint da imagem oficial) não é necessário: a configuração do metastore expande `${env.VAR}` por conta própria, pelo `Configuration` do Hadoop. A `HIVE_VERSION` é lida pelo Dockerfile do Hive (verificação, em tempo de build, do jar do servidor do metastore, `hive-standalone-metastore-server-<versão>.jar`) e pelo `verify-build.sh` da imagem do Spark (verificação dos jars de cliente embutidos); nada lê uma variável `HIVE_VER`. A base roda como root (uid 0): a tarefa 1.4 cria um usuário `hive` não root, define o `USER` e remove os jars do Hadoop de que o metastore não precisa (por exemplo `avro-1.9.2`, netty 4.1.100).
- **PostgreSQL** usa a variante Debian (glibc) `18.7-trixie`, que tem o mesmo digest da tag padrão `18.7` e combina com as demais imagens baseadas em Debian. O Alpine usa musl, cujo suporte a locales é limitado, o que afeta as collations da libc.
- **RustFS** usa a variante padrão `1.0.7` (Alpine/musl, 139 MB comprimida), com o mesmo digest do `latest` upstream. Existe uma variante `1.0.7-glibc` (base Ubuntu 26.04, 199 MB) caso o build musl apresente algum problema.
- **Superset** usa `6.1.0-py312`. As tags `6.1.0` e `6.1.0-lean` são o mesmo build lean sobre Python 3.10.21, que chegou ao fim de vida em outubro de 2026; o preset `py312` constrói o mesmo target `lean` sobre Python 3.12.14.
- **Proxy do socket do Docker: `wollomatic/socket-proxy` 1.14.0** em vez de `tecnativa/docker-socket-proxy`. O wollomatic libera cada método HTTP por uma regex própria sobre os caminhos da API, restringe quais clientes podem se conectar (`-allowfrom`) e quais diretórios do host podem ser montados (`-allowbindmountfrom`), roda como usuário 65534 numa imagem de 6 MB e tem releases assinadas com cosign (da 1.13.0 à 1.14.0 entre agosto e novembro de 2026). O Tecnativa libera seções inteiras da API, e uma única chave global `POST` abre todas as operações de escrita nelas; ele não restringe bind mounts, sua imagem roda como root e sua release mais recente no GitHub (v0.6.0, 2026-11-17) não tem imagem publicada (a tag de imagem mais nova é a v0.5.0).
- **rclone 1.76.1 (`S3_CLI_IMAGE`), escolhido originalmente como a CLI S3 do `storage-init`**, em vez de `amazon/aws-cli` 2.43.7. O rclone tem 34 MB comprimido contra 147 MB, é multi-arquitetura, tem um backend S3 mantido ativamente com o provider genérico `Other` para servidores compatíveis com S3 e pode ser configurado só com variáveis de ambiente `RCLONE_CONFIG_<REMOTE>_*`, então o job one-shot não precisa de arquivo de configuração. Superado na criação de buckets: o `storage-init` do Compose usa a CLI `rc` que vem na imagem do RustFS (0.1.38, pré-1.0), que também cria o usuário e a policy de menor privilégio da carga de trabalho. O rclone fica travado só como candidato aos smoke tests da tarefa 1.7 e à sincronização MinIO para RustFS da tarefa 1.9, e é removido no fim da fase 1 se nenhum dos dois o adotar.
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
| `spark-stack` | `SPARK_*` (incluindo `SPARK_HIVE_METASTORE_SHIM`, que uma mudança do `hive-stack` também precisa reconferir), `SCALA_BINARY_VERSION`, `HADOOP_VERSION`, `HADOOP_AWS_*`, `AWS_SDK_BUNDLE_*`, `ANALYTICS_ACCELERATOR_S3_*`, `DELTA_*`, `JACKSON_DATATYPE_JDK8_*`, `UNITYCATALOG_*`, além do `pyspark-client` em todo `uv.lock` (e do `delta-spark`, só se for adotado) |
| `hive-stack` | `HIVE_*` (`HIVE_IMAGE`, `HIVE_RUNTIME_BASE_IMAGE`, `HIVE_HADOOP_*`, `HIVE_AWS_SDK_BUNDLE_*`) |
| `python` | `PYTHON_VERSION`, `PYTHON_SLIM_IMAGE`, `PYTHON_STANDALONE_*`, o sufixo de Python do `AIRFLOW_IMAGE` |
| `docker-engine` | `DOCKER_CE_VERSION`, `CONTAINERD_IO_VERSION`, `DOCKER_BUILDX_PLUGIN_VERSION`, `DOCKER_COMPOSE_PLUGIN_VERSION`, `BUILDKIT_IMAGE`. O BuildKit precisa casar com o BuildKit embutido no engine, então andam no mesmo pull request; o CI (tarefa 1.8) confere que a versão do BuildKit informada por `docker buildx inspect` é igual à tag do `BUILDKIT_IMAGE` |
| sem grupo | todo o resto: `POSTGRES_JDBC_*`, `JUST_*`, `UV_*`, as imagens de ferramentas do CI, as demais imagens de serviços e as bibliotecas Python de cada `uv.lock` que não sejam o `pyspark-client` (por exemplo numpy, pandas e pyarrow da imagem do Spark: o Renovate as atualiza lock a lock; o `pandas` fica abaixo da 3 e a versão menor do Python é protegida pelo grupo `python`) |

Requisito para a tarefa 1.8: o `renovate.json` restringe o grupo `python` a atualizações de patch dentro do sufixo atual (`3.13.x-slim-trixie`, `-python3.13`; por exemplo com `allowedVersions` ou `matchUpdateTypes`), então uma atualização de versão menor do Python (por exemplo de 3.13 para 3.14) é uma mudança manual em todo o grupo, e as verificações de build falham se alguma imagem divergir.

As ferramentas usadas nos passos abaixo: o `docker-bake.hcl` e o `just build` existem desde as tarefas 1.4 e 1.5; os smoke tests e o `just test` chegam na tarefa 1.7, e o `renovate.json` e o CI na tarefa 1.8.

Passos para uma mudança no `spark-stack`:

1. O Renovate abre um único pull request para o grupo. Nada nele é integrado isoladamente.
2. O `version-researcher` refaz a cadeia a partir de fontes primárias: a versão do Hadoop pelos jars da nova imagem do Spark e pelo `spark-parent`; o `hadoop-aws` e suas dependências de compilação (bundle do SDK, analytics accelerator) pelo `hadoop-project`; o artefato `delta-spark_<versão-menor-do-spark>_2.13` e a versão do Spark no seu POM; as dependências de runtime do Delta contra o `jars/` da imagem; o conector UC; as versões do Python. Ele atualiza todos os checksums e digests e esta página.
3. O `just build` reconstrói as imagens (o `docker buildx bake` puro falha na validação, de propósito: ele não passa o `versions.env`). O build da imagem do Spark falha se o `hadoop-aws` divergir do Hadoop embutido, e toda imagem que traz o `pyspark-client`, e a imagem do Spark, falha se o `pyspark-client` divergir de `SPARK_VERSION` ou se a versão menor do Python divergir de `PYTHON_VERSION`.
4. O CI sobe o core com `docker compose up --wait` e roda os smoke tests (`just test`), com e sem o profile `scale`: leitura e escrita S3A no RustFS, create, insert, update e time travel no Delta, catálogo do metastore, executores distribuídos.
5. O pull request só é integrado quando os smoke tests passam. Atualizações de patch seguem o mesmo caminho; uma nova versão menor do Spark exige também que o `delta-spark_<versão-menor>_2.13` e o conector UC correspondentes existam como versões estáveis.

Passos adicionais para uma mudança no `hive-stack`: além das verificações acima, refaça o diff das cinco configurações do metastore que desligam os recursos do Iceberg contra os padrões do novo `MetastoreConf`: as três listas de classes (`metastore.task.threads.remote`, `compactor.table.optimizers`, `metastore.catalog.servlet.factory`) e as duas portas de servlet (`metastore.catalog.servlet.port`, `hive.metastore.properties.servlet.port`). Confira também que o shim do Spark (`SPARK_HIVE_METASTORE_SHIM`) ainda existe. O estágio de build do Hive confere que as classes citadas nas três listas existem nos jars, mas nada confere as chaves de porta: uma chave de porta renomeada seria ignorada e o padrão passaria a valer, quebrando a H6 sem aviso.

## Ferramentas

Ferramentas de build e de CI, resolvidas em 2026-12-11 (insumos das tarefas 1.4, 1.5 e 1.8). Todo valor está no `versions.env`, exceto as GitHub Actions: elas são travadas por SHA completo de commit, com a tag da versão em comentário, nos arquivos de workflow em `.github/workflows/` (CLAUDE.md, regra 3, exceções), de modo que um pull request de atualização revisa o SHA e a tag juntos.

### apt reproduzível

**Consumidores.** O `UBUNTU_SNAPSHOT` é usado pelas duas imagens construídas localmente: a do Hive Metastore (noble) e a do Spark (jammy) apontam o apt para o snapshot e atualizam **somente** `libc6`, `libc-bin` e `locales` a partir dele (noble `2.39-0ubuntu8.12` para `8.13`, jammy `2.35-0ubuntu3.18` para `3.19`, porque a glibc das imagens base é anterior a uma correção publicada); nada mais é instalado. O `DEBIAN_SNAPSHOT` está **reservado**: sem consumidor hoje, removido no fim da fase 1 se continuar sem uso (mesmo tratamento do `S3_CLI_IMAGE`). As receitas abaixo foram testadas para as três bases.

Um `apt-get install` num Dockerfile resolve para o que o repositório contém na hora do build, então dois builds do mesmo Dockerfile diferem. Os serviços de snapshot do Ubuntu e do Debian servem o repositório como ele estava num dado momento, e o `versions.env` trava esse momento:

| Chave | Valor | Usada por | Repositório |
|---|---|---|---|
| `UBUNTU_SNAPSHOT` | `20261211T000000Z` | `HIVE_RUNTIME_BASE_IMAGE` (Ubuntu 24.04 noble, apt 2.8.4) e `SPARK_IMAGE` (Ubuntu 22.04 jammy, apt 2.4.15): `--only-upgrade libc6 libc-bin locales` | `https://snapshot.ubuntu.com/ubuntu/<ID>/` |
| `DEBIAN_SNAPSHOT` | `20261211T000000Z` | reservado (sem consumidor hoje); valeria para imagens baseadas na `PYTHON_SLIM_IMAGE` (Debian 13 trixie, apt 3.0.4) | `http://snapshot.debian.org/archive/debian/<ID>/` e `.../debian-security/<ID>/` |

O ID é um timestamp UTC, `YYYYMMDDTHHMMSSZ`. O Ubuntu serve qualquer timestamp posterior a 2023-03-01 ([serviço de snapshot](https://documentation.ubuntu.com/server/how-to/software/snapshot-service/)); o Debian redireciona um timestamp para o estado mais próximo do repositório. Os IDs são atualizados à mão (pelo `version-researcher`), junto com os digests das imagens base; o Renovate não os atualiza. Regra: o snapshot precisa ser **mais novo que a data de build da imagem base**, senão o apt pode precisar rebaixar um pacote já instalado e o build falha.

**Receita: reescrever as fontes para a URL do snapshot.** É a mesma em qualquer versão do apt e em qualquer arquitetura e deixa exatamente uma fonte, então nada resolve do repositório ao vivo. Em cada Dockerfile, com `ARG UBUNTU_SNAPSHOT` (ou `DEBIAN_SNAPSHOT`) alimentado pelo `versions.env`, e como `root`:

```dockerfile
# noble (HIVE_RUNTIME_BASE_IMAGE): a imagem usa o arquivo deb822 ubuntu.sources
RUN set -eux; \
    printf '%s\n' \
      'Types: deb' \
      "URIs: https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/" \
      'Suites: noble noble-updates noble-security' \
      'Components: main universe' \
      'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg' \
      > /etc/apt/sources.list.d/ubuntu.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade libc6 libc-bin locales; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt /var/log/apt /var/log/dpkg.log /var/log/alternatives.log \
           /var/cache/ldconfig/aux-cache /var/cache/debconf/*-old

# jammy (SPARK_IMAGE): a imagem usa o /etc/apt/sources.list de uma linha por fonte
RUN set -eux; \
    printf '%s\n' \
      "deb https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/ jammy main universe" \
      "deb https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/ jammy-updates main universe" \
      "deb https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/ jammy-security main universe" \
      > /etc/apt/sources.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade libc6 libc-bin locales; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt /var/log/apt /var/log/dpkg.log /var/log/alternatives.log \
           /var/cache/ldconfig/aux-cache /var/cache/debconf/*-old

# trixie (PYTHON_SLIM_IMAGE): a imagem usa o arquivo deb822 debian.sources
RUN set -eux; \
    printf '%s\n' \
      'Types: deb' \
      "URIs: http://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}/" \
      'Suites: trixie trixie-updates' \
      'Components: main' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp' \
      '' \
      'Types: deb' \
      "URIs: http://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}/" \
      'Suites: trixie-security' \
      'Components: main' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp' \
      > /etc/apt/sources.list.d/debian.sources; \
    apt-get -o Acquire::Check-Valid-Until=false update; \
    apt-get install -y --no-install-recommends <pacotes>; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt /var/log/apt /var/log/dpkg.log /var/log/alternatives.log \
           /var/cache/ldconfig/aux-cache /var/cache/debconf/*-old
```

Observações:

- O usuário padrão da imagem do Spark não é root: use `USER root` no passo e volte ao usuário original depois. A imagem base do Hive já roda como root.
- As linhas `Suites:` omitem `*-backports`; `restricted` e `multiverse` também ficam de fora. Acrescente-os, com a mesma URL de snapshot, só se algum pacote precisar.
- O `Check-Valid-Until=false` é necessário só no Debian: os `InRelease` do snapshot de `trixie-updates` e `trixie-security` trazem `Valid-Until` sete dias depois do `Date`, então o apt os recusa quando o snapshot tem mais de uma semana. O arquivo do `trixie` não tem esse campo; os arquivos do snapshot do Ubuntu também não.
- A integridade não depende do transporte: o apt verifica o `InRelease` assinado contra o chaveiro da distribuição indicado em `Signed-By`. O Ubuntu usa https (as imagens do Spark e do Hive têm `ca-certificates`); o Debian foi testado com http.
- Não usados de propósito: a opção `--snapshot` do próprio apt, o campo `Snapshot:` e o `APT::Snapshot`. Testados na imagem noble travada (apt 2.8.4), eles ainda baixam os índices ao vivo de `archive.ubuntu.com` e `security.ubuntu.com` ao lado dos do snapshot; o apt 2.4.15 do jammy exige `[snapshot=yes]` em cada linha de fonte (documentação do Ubuntu, não executado); e a tabela interna de hosts do apt não tem entrada para `ports.ubuntu.com`, o espelho usual do arm64 (`apt-config dump`). No trixie (apt 3.0.4) a opção `--snapshot` também misturou fontes ao vivo e de snapshot.
- O `debian.sources` da `python:3.13.18-slim-trixie` já menciona um snapshot (`# http://snapshot.debian.org/archive/debian/20261123T000000Z`), mas só num comentário: a fonte dele é o `deb.debian.org` ao vivo. A receita substitui o arquivo.
- As receitas foram executadas como builds Docker em amd64 com as imagens base travadas; o arm64 foi verificado só por HTTP (os hosts de snapshot servem os índices e os arquivos de pool do arm64 dos mesmos IDs), sem rodar um build arm64.
- Um build que não alcança o host de snapshot falha; nunca recorre ao repositório ao vivo.
- Mantenha a linha de limpeza inteira (listas do apt, `/var/cache/apt`, `/var/log/apt`, `dpkg.log`, `alternatives.log`, o `aux-cache` do ldconfig e os arquivos `*-old` do debconf), exatamente como em `images/hive/Dockerfile` e `images/spark/Dockerfile`: esses arquivos carregam timestamps e caches, e removê-los é o que mantém as camadas reproduzíveis.

### Imagens de ferramentas do CI (tarefa 1.8)

Todas rodam como containers por digest, então os workflows não precisam de nenhuma action instaladora. Cada digest é o do índice multi-arch; cada ferramenta foi executada uma vez em 2026-12-11 (`docker run --rm`).

A versão de cada ferramenta é a tag da sua chave no `versions.env`.

| Ferramenta | Chave no `versions.env` | Observações |
|---|---|---|
| hadolint | `HADOLINT_IMAGE` | `ghcr.io` e Docker Hub têm o mesmo digest. Sem assinatura |
| ShellCheck | `SHELLCHECK_IMAGE` | Só no Docker Hub. Sem assinatura |
| Trivy | `TRIVY_IMAGE` | Scanner de vulnerabilidades e gerador de SBOM; veja abaixo. Assinada keyless |
| cosign | `COSIGN_IMAGE` | Verificação de assinaturas. Assinada keyless (identidade `keyless@projectsigstore.iam.gserviceaccount.com`, emissor `https://accounts.google.com`) |

**Scanner: Trivy em vez do Grype** (comparados em 2026-12-11; o Grype não é travado, e a `anchore/grype` é citada só a título informativo). Os dois têm manutenção ativa: nessa data a release mais recente do Trivy era a 0.77.0 (2026-12-01, depois de três releases 0.76.x entre 2026-10-14 e 2026-11-05) e a do Grype era a 0.122.1 (2026-11-18, depois da 0.122.0 em 2026-11-16).

| Critério | Trivy | Grype |
|---|---|---|
| Banco de vulnerabilidades | `trivy-db` (cerca de 2 GB descompactado) de `ghcr.io/aquasecurity/trivy-db`, com espelhos de reserva. Escanear JARs baixa também o Java DB (download de 967 MiB, 1,6 GB descompactado, medidos), usado para identificar JARs sem metadados do Maven | Um só banco, de 218 MB (`vulnerability-db_v6.1.10`, 2026-12-11), de `grype.anchore.io`; sem segundo banco |
| Offline | Verificado: depois de uma execução online, `--skip-db-update --skip-java-db-update --offline-scan` escaneou uma imagem com `--network none` ([documentação air-gap](https://trivy.dev/docs/latest/advanced/air-gap/)) | `grype db import`, `GRYPE_DB_AUTO_UPDATE=false` (não executado) |
| SBOM | Nativo: `--format cyclonedx` gerou CycloneDX 1.7 a partir de uma imagem (verificado); SPDX também; escaneia SBOMs | Lê SBOMs; gerar um exige o Syft, uma segunda ferramenta e uma segunda imagem travada |
| Riscos aceitos | `.trivyignore.yaml` com `statement` e `expired_at` para cada ID ([documentação](https://trivy.dev/docs/latest/configuration/filtering/)), então um risco aceito em [Notas de segurança](#notas-de-seguranca-e-riscos-aceitos) pode expirar e é revisto | regras `ignore` no `.grype.yaml` e OpenVEX |
| Proveniência da imagem | O índice da imagem é assinado keyless pelo workflow de release da Aqua; verificado com cosign (abaixo) | Nenhuma assinatura cosign encontrada com `cosign verify` |

O preço do Trivy é o tamanho do banco e um incidente de cadeia de suprimentos: em 2026-03-19 e 2026-03-22 foram publicados, com credenciais roubadas, um release malicioso v0.69.4 do Trivy, tags reescritas à força (force-push) de `aquasecurity/trivy-action` e `aquasecurity/setup-trivy` e as imagens 0.69.5 e 0.69.6 no Docker Hub ([GHSA-69fq-xp46-6x23](https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23)); o advisory lista a 0.69.3 e anteriores como não afetadas, e os releases imutáveis do GitHub foram ativados no projeto em 2026-03-03; a versão travada está bem além das afetadas. As mitigações fazem parte da decisão:

- rodar o Trivy só pelo `TRIVY_IMAGE` (digest), nunca pela `aquasecurity/trivy-action`, pela `aquasecurity/setup-trivy` nem por script de instalação;
- verificar a imagem com cosign antes do primeiro scan de uma execução: `cosign verify --certificate-identity "https://github.com/aquasecurity/trivy/.github/workflows/reusable-release.yaml@refs/tags/v${TRIVY_TAG}" --certificate-oidc-issuer https://token.actions.githubusercontent.com "$TRIVY_IMAGE"`, em que o workflow deriva `TRIVY_TAG` da tag do `TRIVY_IMAGE`, então nenhum literal de versão fica no workflow (a identidade foi verificada para o digest do índice da tag travada, no `ghcr.io` e no Docker Hub; sua forma é `.../reusable-release.yaml@refs/tags/v<versão>`);
- guardar em cache o `~/.cache/trivy` (cerca de 3,6 GB com o Java DB) entre execuções, com chave por data, em vez de baixá-lo a cada execução; se uma execução não puder usar a rede, use as opções offline acima.

Se o tamanho do banco ou o histórico do incidente virar problema, o Grype é a substituição: exige `GRYPE_IMAGE` e `SYFT_IMAGE` no `versions.env`.

### Verificando com cosign as imagens de terceiros travadas (tarefa 1.8)

Só imagens que publicam assinaturas podem ser verificadas. Conferido em 2026-12-11 com a `COSIGN_IMAGE`:

| Imagem | Resultado |
|---|---|
| `DOCKER_SOCKET_PROXY_IMAGE` (wollomatic/socket-proxy 1.14.0) | Assinada com um **par de chaves**, não keyless: o digest do `versions.env` verifica com a chave pública do projeto (assinatura guardada no Docker Hub; entrada no Rekor verificada offline) |
| `TRIVY_IMAGE` | Assinada keyless (identidade do GitHub Actions acima) |
| `HADOLINT_IMAGE`, `SHELLCHECK_IMAGE`, Grype | Nenhuma assinatura encontrada |

Âncora de confiança do proxy do socket (fica no workflow do CI, não no `versions.env`, para que um pull request de atualização não consiga substituí-la):

```
-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEYdXlfRbkO6KqPU7Khn1mSjbOIaD3
um421A0NeT1wi840iWNp6MVKyj3tpnAyaQcLgd5/22O+eEHY+5+EHwB+eA==
-----END PUBLIC KEY-----
```

ECDSA P-256; SHA-256 da codificação DER `4c35848505d94226aaf5112e69e46674434a02fd2a5b951414e9049ada0c3928`; SHA-256 do arquivo PEM `d42f66d2cf647897edc9a6425449d949e6a75e5cf20c5cd18ea7bd369701e5b1`. Fontes primárias, todas idênticas: [`cosign.pub` na tag 1.14.0](https://raw.githubusercontent.com/wollomatic/socket-proxy/1.14.0/cosign.pub) (e no `main` e na 1.0.0), [`SECURITY.md`](https://github.com/wollomatic/socket-proxy/blob/main/SECURITY.md) (assinado em PGP pelo mantenedor, "Signed Docker Images"), [wollomatic.de/socket-proxy/cosign.pub](https://wollomatic.de/socket-proxy/cosign.pub) e o [README](https://github.com/wollomatic/socket-proxy#readme) ("Every socket-proxy release image is signed with Cosign"). Comando: `cosign verify --key cosign.pub "$DOCKER_SOCKET_PROXY_IMAGE"` (o cosign 3.1.6 aceita o formato de assinatura legado usado aqui). O CI verifica com o arquivo de chave versionado ao lado do workflow e falha se o SHA-256 do arquivo diferir do valor acima.

### Comportamento do build de Dockerfile (verificado)

**Um só BuildKit nos builds locais e no CI.** Os Dockerfiles não têm linha `# syntax=`: o frontend do Dockerfile é o embutido no BuildKit, e o BuildKit vem com o Docker Engine travado (a versão do BuildKit informada por `docker buildx inspect default` no engine travado, que é a tag do `BUILDKIT_IMAGE`). O CI usa o mesmo BuildKit: o workflow lê o `BUILDKIT_IMAGE` (um digest de índice multi-arch) do `versions.env` e o passa ao `docker/setup-buildx-action` como `driver-opts: image=<BUILDKIT_IMAGE>` (driver docker-container). Sem isso a action baixa a `moby/buildkit:buildx-stable-1`, que não é travada. O `BUILDKIT_IMAGE` e as chaves do engine formam o grupo `docker-engine` do Renovate; o CI confere que a versão do BuildKit de `docker buildx inspect` é igual à tag do `BUILDKIT_IMAGE`.

Verificado em 2026-12-11 no engine travado, um Dockerfile sem linha `# syntax=` executa `COPY --from=<imagem>@sha256:...` e `ADD --checksum=sha256:... <URL https>`, e falha com `digest mismatch` quando o checksum está errado. Arquivos adicionados com `ADD` a partir de uma URL são criados com modo `0600` e pertencem ao root: acrescente `--chmod=0644` quando um usuário não root precisar lê-los (por exemplo os JARs em `/opt/spark/jars`).

### Fatos sobre as imagens construídas (tarefas 1.4 e 1.5)

- O Spark fala com o HMS 4.2.1 pelo shim 4.1 (`SPARK_HIVE_METASTORE_SHIM`), usando um conjunto podado de jars do cliente Hive 4.2.1 (147 jars) embutido em `/opt/hive-metastore-client`. O cliente Hive 2.3 embutido no Spark falha contra o HMS 4.2.1 com `Invalid method name: 'get_table'`.
- A variável do endpoint S3 é `AWS_ENDPOINT_URL` (padrão, lida nativamente por clientes boto3 e `object_store`); a `S3_ENDPOINT_URL` não existe mais.
- As imagens construídas localmente se chamam `flumendata.local/hive:<HIVE_VERSION>` e `flumendata.local/spark:<SPARK_VERSION>` (qualificadas por registry, nunca resolvíveis no Docker Hub).
- A `HIVE_VER` foi removida: nada a lê.
- O Trivy precisa de `--timeout 60m` para escanear a imagem do Spark.
- **Identidade de runtime do Spark (condição C4, ligada à H3).** A imagem do Spark roda como o usuário dedicado `sparkrt`, uid e gid 10002, sem grupos suplementares e com shell `nologin`; seu home é `/opt/spark/work-dir`. O `/opt/spark` continua de `185:185`, como a imagem base o entrega, enquanto `/opt/python`, `/opt/hive-metastore-client`, os jars adicionados e a configuração pertencem ao root. Só o `/opt/spark/work-dir` é gravável (além do `/tmp` e dos diretórios temporários usuais do SO); `HOME`, `SPARK_LOG_DIR`, `SPARK_WORKER_DIR`, `SPARK_PID_DIR` e `spark.local.dir` ficam todos sob ele. O `verify-build.sh` confere isso em tempo de build (uid não root e diferente de 185, shell nologin, nenhum arquivo gravável por grupo ou outros fora do diretório de trabalho, nenhum arquivo setuid ou setgid). O Compose nunca deve iniciar o Spark como root nem como 185, porque o entrypoint da imagem base, quando iniciado como root, passa a rodar como o uid 185.
- **Identidade Hadoop.** A imagem do Spark define `HADOOP_USER_NAME=spark`, então o dono dos bancos e tabelas no metastore, o usuário mostrado pelas UIs do Spark e do History e o dono dos objetos do S3A continuam `spark`, seja qual for o usuário do SO (`sparkrt`). O Compose não deve sobrescrevê-la; o `verify-build.sh` confere o valor.
- **`connect-repl` removido.** O `/opt/spark/jars/connect-repl` (o cliente `spark-connect-shell`) não está na imagem; a contagem de CRITICAL do Spark caiu de acordo (veja [Achados do Trivy aceitos](#achados-do-trivy-aceitos-nas-imagens-construidas)).
- **Configurações do metastore que desligam os recursos do Iceberg** (`metastore-site.xml` da imagem do Hive; os jars do Iceberg continuam removidos): `metastore.catalog.servlet.factory` é `org.apache.hadoop.hive.metastore.PropertyServlet`, porque o metastore carrega a classe da factory do servlet de catálogo incondicionalmente na partida, seja qual for a porta, e a factory padrão é uma classe do Iceberg; `metastore.catalog.servlet.port` e `hive.metastore.properties.servlet.port` ficam fixadas em `-1` (a porta do próprio servlet de propriedades, que impede essa factory de devolver um servlet) como segunda proteção, para que ela nunca dependa de um valor padrão; `compactor.table.optimizers` é só o otimizador de tabelas Acid; `metastore.task.threads.remote` é a lista padrão sem o serviço de housekeeping do Iceberg. Reativar o Iceberg significa restaurar os jars e estas configurações e colocar o servlet atrás do gateway autenticado (condição H6).
- **Ferramentas de build.** `just lock <imagem> [argumentos do uv lock]` regenera o `images/<imagem>/uv.lock` com o uv travado, a partir do `images/lock.Dockerfile` (genérico para toda imagem). O `just build` deriva `SOURCE_DATE_EPOCH` e o rótulo de revisão do último commit que alterou alguma das entradas das imagens (`images/hive`, `images/spark`, `conf/hive`, `conf/spark`, `versions.env`, `docker-bake.hcl`), então um commit só de documentação mantém o cache de build; quando esses caminhos têm alterações não commitadas, a revisão recebe o sufixo `-dirty`. Sem histórico do git o valor de reserva é o timestamp Unix `1767225600` (2026-01-01T00:00:00Z) e a revisão `unknown`; builds a partir de um tarball continuam reproduzíveis.
- **Verificação de reprodutibilidade (2026-12-11).** Dois builds `--no-cache` da mesma árvore deram IDs de imagem idênticos para cada imagem. Os IDs não são registrados aqui: vieram de uma árvore não commitada e não podem ser reproduzidos a partir de nenhum commit. O CI da tarefa 1.8 registra os IDs das imagens por commit.

## Notas de segurança e riscos aceitos

Advisories conhecidos nos componentes travados e o que é feito a respeito (dados de advisories do [OSV](https://osv.dev/) e da GitHub Advisory Database, consultados em 2026-12-11).

| Item | Advisories | Decisão | Responsável |
|---|---|---|---|
| Runtime Java da imagem do Spark | A `apache/spark:4.2.1` traz o Temurin 21.0.13+9, afetado pelo [advisory do OpenJDK de 2026-11-17](https://openjdk.org/groups/vulnerability/advisories/2026-11-17) (por exemplo CVE-2026-114938, hotspot/compiler, CVSS 8.1, Java 17/21/25/27) | Resolvido: o `SPARK_IMAGE` é a `library/spark`, reconstruída com o Temurin 21.0.13.1+2, ou seja, OpenJDK 21.0.13.1 (2026-11-17) | tarefa 0.3 (concluída) |
| Jackson 2.21.2, netty 4.2.13.Final e snappy-java 1.1.10.8 embutidos no Spark | `jackson-databind` 2.21.2: 16 advisories, 5 altos (por exemplo [GHSA-j3rv-43j4-c7qm](https://github.com/advisories/GHSA-j3rv-43j4-c7qm), [GHSA-cxp5-3px4-pw24](https://github.com/advisories/GHSA-cxp5-3px4-pw24)); `jackson-core` 2.21.2: 3 altos (por exemplo [GHSA-p6pp-m3f8-5c89](https://github.com/advisories/GHSA-p6pp-m3f8-5c89)); todos corrigidos na 2.21.7. netty 4.2.13: crítico [GHSA-c4c3-7fpv-j4q5](https://github.com/advisories/GHSA-c4c3-7fpv-j4q5) (corrigido na 4.2.17) e altos em `codec-http`, `codec-http2`, `codec-compression`, `handler`. snappy-java 1.1.10.8: [GHSA-gwq9-9ffj-mvrv](https://github.com/advisories/GHSA-gwq9-9ffj-mvrv), [GHSA-q233-g92q-qxp6](https://github.com/advisories/GHSA-q233-g92q-qxp6) (corrigidos na 1.1.10.9) | Decidido na tarefa 1.5: sem sobrescrita (são jars do próprio Spark, e substituí-los diverge da distribuição testada); as trocas opcionais estão no backlog, veja [Achados do Trivy aceitos](#achados-do-trivy-aceitos-nas-imagens-construidas) | tarefa 1.5 (concluída) |
| netty relocado dentro dos bundles do AWS SDK | O SDK 2.35.4 embute o netty 4.1.126.Final e o SDK 2.24.6 o 4.1.100.Final (`netty.version` do `aws-sdk-java-pom`); por exemplo o [GHSA-57rv-r2g8-2cj3](https://github.com/advisories/GHSA-57rv-r2g8-2cj3), do lado do cliente (dessincronização de respostas no `HttpClientCodec`, alto), corrigido na 4.1.133.Final | Aceito: o S3A só fala com o endpoint interno do RustFS | tarefas 1.4, 1.5 |
| Jars e runtime do Hive Metastore (como analisado antes do build) | `libthrift` 0.16.0: 4 altos (por exemplo [GHSA-6h9h-5c4r-fqgf](https://github.com/advisories/GHSA-6h9h-5c4r-fqgf), [GHSA-8wv5-x4w7-5gww](https://github.com/advisories/GHSA-8wv5-x4w7-5gww)); jetty 9.4.57 e 9.4.53: [GHSA-355h-qmc2-wpwf](https://github.com/advisories/GHSA-355h-qmc2-wpwf); `log4j-core` 2.24.3: 5 moderados (por exemplo [GHSA-6hg6-v5c8-fphq](https://github.com/advisories/GHSA-6hg6-v5c8-fphq)); netty 4.1.100.Final; `jackson-databind` 2.12.7.1 e 2.16.1; `avro` 1.9.2 nas bibliotecas do Hadoop: crítico [GHSA-r7pg-v2c8-mfg3](https://github.com/advisories/GHSA-r7pg-v2c8-mfg3) (CVE-2024-47561). JRE 21.0.3 | Removidos na tarefa 1.4: o JRE (substituído pela `HIVE_RUNTIME_BASE_IMAGE`), o `avro` 1.9.2, o netty 4.1.100, o jetty 9.4.53 e o `jackson-databind` 2.12.7.1 do Hadoop (`images/hive/Dockerfile`; nenhum deles está na `flumendata.local/hive`). Os jars restantes são aceitos, veja [Achados do Trivy aceitos](#achados-do-trivy-aceitos-nas-imagens-construidas) (H1, H6) | tarefa 1.4 (concluída) |
| Imagens do servidor do Unity Catalog | A 0.7.0 e a 0.8.0 rodam sobre o Alpine 3.20.9, cujo suporte [terminou em 2026-04-01](https://alpinelinux.org/releases/), com Java 17.0.18 (Corretto 17.0.18.9.1 na 0.7.0, um runtime 17.0.18 gerado com jlink na 0.8.0), na faixa do advisory do OpenJDK de 2026-11-17 | Não usadas antes da fase 5; a prova de conceito reconstrói o servidor sobre uma base Temurin travada | tarefa 5.3 |
| Padrões do RustFS | A imagem define `RUSTFS_CONSOLE_CORS_ALLOWED_ORIGINS=*` ([Dockerfile](https://github.com/rustfs/rustfs/blob/1.0.7/Dockerfile)); o build padrão inclui servidores FTPS e WebDAV ([README](https://github.com/rustfs/rustfs/blob/1.0.7/README.md)) | Definir CORS com origens explícitas; manter desligados os listeners de protocolos alternativos; publicar só as portas S3 e do console | tarefa 1.2 |
| Imagens que rodam como root | A imagem `caddy` não define usuário; a `rclone` também não, mas não é usada pelo Compose (veja a matriz) | Rodar o `caddy` com usuário não root; se o rclone for adotado na tarefa 1.7 ou 1.9, rodá-lo também como não root | tarefas 1.7, 1.9, 5.1 |
| Delta sobre S3A: log store de escritor único | O modo S3 padrão do Delta é de cluster único: escritas concorrentes numa tabela precisam vir de um único driver Spark, porque o S3 não oferece exclusão mútua; escritas concorrentes de vários drivers "podem causar perda de dados" ([configuração de storage do Delta](https://docs.delta.io/delta-storage/)) | Aceito. A restrição é **um driver**, não um cluster: um driver Spark, o servidor Spark Connect, grava as tabelas compartilhadas. Pipelines, jobs do Airflow e gravações de resultados do benchmark passam por `sc://spark-connect:15002`, ou nunca gravam a mesma tabela ao mesmo tempo; um segundo driver Spark ou outra engine que grave Delta (Trino, as engines do benchmark) não pode gravar uma tabela em que o servidor Connect possa gravar ao mesmo tempo (ADR-003) | tarefas 1.7, 2.3, 4.x |
| Jars do cliente Hive sob o shim 4.1 | O Spark 4.2 documenta versões de metastore até a 4.1.0; os jars do cliente são 4.2.1 | Aceito, a confirmar pelos smoke tests da tarefa 1.7 (teste de catálogo); reconferir a cada atualização do `HIVE_IMAGE` ou do Spark, que andam nos grupos `hive-stack` e `spark-stack` | tarefas 1.5, 1.7 |
| Proxy do socket do Docker | Advisory passado [GHSA-c7vj-4cqh-8cv9](https://github.com/wollomatic/socket-proxy/security/advisories/GHSA-c7vj-4cqh-8cv9) (`-allowbindmountfrom` não restringia toda origem de bind mount; 1.8.0 a 1.12.3, corrigido na 1.13.0; a 1.14.0 travada não é afetada) | Testes negativos: um bind mount fora do caminho permitido e `Privileged: true` precisam ser rejeitados; o CI verifica a assinatura cosign com a chave pública do projeto (veja [Ferramentas](#verificando-com-cosign-as-imagens-de-terceiros-travadas-tarefa-18)) | tarefas 3.2, 1.8 |
| Idade da imagem do Superset | A `6.1.0-py312` foi reconstruída pela última vez em 2026-09-21; a 7.0 ainda é release candidate (`7.0.0rc3`) | Escanear a imagem; acompanhar o GA da 7.0 | tarefa 2.4 |
| Varredura de imagens | — | Varredura de vulnerabilidades de toda imagem travada e construída no CI com o Trivy (`TRIVY_IMAGE`), com um arquivo de ignorados que expira para os riscos aceitos acima; veja [Ferramentas](#ferramentas) | tarefa 1.8 |

### Achados do Trivy aceitos nas imagens construídas

Varredura das imagens construídas `flumendata.local/hive:<HIVE_VERSION>` e `flumendata.local/spark:<SPARK_VERSION>` com o Trivy travado (HIGH e CRITICAL, 2026-12-11): a imagem do Hive tem 54 achados HIGH e 1 CRITICAL. Para a imagem do Spark a varredura achou 101 HIGH e 3 CRITICAL; os jars do cliente `connect-repl` foram removidos depois (o cliente `spark-connect-shell`, `/opt/spark/jars/connect-repl`), então os números abaixo, **92 HIGH e 2 CRITICAL** (CVE-2026-75595 duas vezes: o bundle do SDK e o `netty-handler` 4.2.13), são a lista varrida menos os achados localizados nesse diretório e **não foram varridos de novo**. Todo achado restante listado nos resumos das varreduras está num jar de terceiros embutido pelo Spark, pelo Hadoop ou pelo Hive ou num bundle do AWS SDK (nenhum pacote do SO aparece), e corrigir um deles significa trocar um jar ou um bundle que o projeto qualificou como um todo. As decisões abaixo são do revisor de segurança. O arquivo de ignorados do Trivy, com expiração, da tarefa 1.8 é gerado a partir desta tabela, por isso cada linha lista todos os IDs que cobre.

**Condições de que a aceitação depende** (condições obrigatórias a partir da tarefa 1.6; quebrar uma reabre toda linha que a cita):

- **H1.** HMS 9083, RPC do Spark 7077, as portas de worker, executor e block manager e o PostgreSQL nunca são publicados. Os clientes (Jupyter, Airflow, o bench runner) alcançam só o Spark Connect 15002 e o Trino, nunca o metastore nem o RPC do Spark, por uma rede de cluster separada.
- **H2.** O Spark Connect, as UIs do Spark e o History Server publicam só em `LOCAL_BIND_ADDRESS`; a LAN os alcança só pelo gateway autenticado.
- **H3.** Todo serviço do metastore e do Spark roda com `no-new-privileges`, `cap_drop: ALL` e `read_only`, com `/tmp` próprio em tmpfs e só o diretório de trabalho e o `spark.local.dir` graváveis. O Compose nunca deve iniciar o Spark como root nem como uid 185: o entrypoint da imagem base, quando iniciado como root, passa a rodar como o uid 185, e o usuário de runtime dedicado é o `sparkrt` (condição de segurança C4, veja [Fatos sobre as imagens construídas](#fatos-sobre-as-imagens-construidas-tarefas-14-e-15)).
- **H4 (recomendada).** `spark.authenticate` com um segredo gerado pelo `scripts/gen-secrets.sh`.
- **H5.** O S3A fala só com o RustFS interno. Apontá-lo para um endpoint externo ou TLS exige nova revisão.
- **H6.** O metastore mantém Thrift binário, as duas proteções (`metastore.catalog.servlet.factory=org.apache.hadoop.hive.metastore.PropertyServlet` e `hive.metastore.properties.servlet.port=-1`, além de `metastore.catalog.servlet.port=-1`) e os jars do catálogo REST removidos.

| Achado (pacote, versão, onde) | IDs | Alcance e decisão | Condições |
|---|---|---|---|
| netty relocado dentro dos bundles do AWS SDK: 4.1.100 no `bundle-2.24.6` (Hive), 4.1.126 no `bundle-2.35.4` (Spark); módulos `netty-codec`, `-codec-http`, `-codec-http2`, `-handler` | CRITICAL CVE-2026-75595 / GHSA-c4c3-7fpv-j4q5 (`netty-handler`); HIGH CVE-2026-42583 / GHSA-mj4r-2hfc-f8p6, CVE-2026-59901 / GHSA-558v-64gr-wgg4, CVE-2026-33870 / GHSA-pwqr-wmgm-9rr8, CVE-2026-42584 / GHSA-57rv-r2g8-2cj3, CVE-2026-42587 / GHSA-f6hv-jmp6-3vwv, CVE-2026-55831 / GHSA-6jqx-86gh-f27w, CVE-2026-55833 / GHSA-mvh2-crg5-v77c, CVE-2026-56745 / GHSA-jppx-w49h-x2qq, CVE-2026-33871 / GHSA-w9fj-cfpg-grvv, CVE-2026-56819 / GHSA-93wv-jw9v-4972, CVE-2026-44249 / GHSA-3qp7-7mw8-wx86, CVE-2026-45416 / GHSA-x4gw-5cx5-pgmh, CVE-2026-50010 / GHSA-c653-97m9-rcg9, e só no Hive CVE-2025-55163 / GHSA-prj3-ccx8-p6x4, CVE-2025-24970 / GHSA-4g8c-wm8x-jfhw | O CRITICAL é do tratamento de SNI no lado servidor, que o cliente S3A não usa (avaliado, não testado); o netty do SDK é só cliente do RustFS interno. **Aceitar.** Um bundle de SDK mais novo não é recomendado (diverge do que o `hadoop-aws` foi qualificado para usar) | H1, H5 |
| netty 4.2.13.Final do próprio Spark (`netty-handler`, `-codec-http`, `-codec-http2`, `-codec-compression`, `-resolver-dns`; as cópias que estavam dentro do jar de cliente `connect-repl` removido se foram, contagem derivada, não varrida de novo) | CVE-2026-75595 / GHSA-c4c3-7fpv-j4q5 (CRITICAL), CVE-2026-44249 / GHSA-3qp7-7mw8-wx86, CVE-2026-45416 / GHSA-x4gw-5cx5-pgmh, CVE-2026-50010 / GHSA-c653-97m9-rcg9, CVE-2026-55831 / GHSA-6jqx-86gh-f27w, CVE-2026-55833 / GHSA-mvh2-crg5-v77c, CVE-2026-56745 / GHSA-jppx-w49h-x2qq, CVE-2026-56819 / GHSA-93wv-jw9v-4972, CVE-2026-59901 / GHSA-558v-64gr-wgg4, CVE-2026-45674 / GHSA-676x-f7gg-47vc, CVE-2026-47691 / GHSA-5pvg-856g-cp85 | São jars do próprio Spark na rede interna do Spark. **Aceitar até um patch release do Spark** que atualize o netty; sobrescrever o netty dentro do Spark não é recomendado | H1, H2 |
| Jackson, todas as cópias: `jackson-databind` e `jackson-core` 2.21.2 (jars do Spark), 2.19.2 (`parquet-jackson`), 2.18.6 (embutido no `hadoop-client-runtime`), 2.18.1 (`parquet-hadoop-bundle`), 2.16.1 (`lib` do Hive, `hive-metastore-client` do Spark) | databind: CVE-2026-54512 / GHSA-j3rv-43j4-c7qm, CVE-2026-54513 / GHSA-rmj7-2vxq-3g9f, CVE-2026-68497 / GHSA-q4xh-88c3-wmh7, CVE-2026-91776 / GHSA-wv8q-qhhj-9h54, CVE-2026-91777 / GHSA-cxp5-3px4-pw24; core: CVE-2026-68494 / GHSA-r7wm-3cxj-wff9, CVE-2026-89407 / GHSA-p6pp-m3f8-5c89, CVE-2026-89425 / GHSA-7hhh-6rmp-j9qf | Nenhum default typing está ativo (avaliado, não testado). **Aceitar** | H1, H2 |
| `libthrift` 0.16.0 (`lib` do Hive, `jars` do Spark, `hive-metastore-client` do Spark) | CVE-2026-43869 / GHSA-7pwc-h2j2-rjgj, CVE-2026-43871 / GHSA-8wv5-x4w7-5gww, CVE-2026-48586 / GHSA-6h9h-5c4r-fqgf | A correção (0.23.0 e 0.24.0) exige um release do Hive; a porta Thrift nunca é publicada. **Aceitar** | H1 |
| jetty 9.4.57 (`jetty-http`, `jetty-security` do Hive), 9.4.58 embutido no `hadoop-client-runtime`, 12.1.8 `jetty-security` no `spark-core` | CVE-2026-2332 / GHSA-355h-qmc2-wpwf, CVE-2026-10050 / GHSA-2fvj-hgj9-j2gr | Os endpoints web são as UIs do Spark atrás do gateway; os servlets HTTP do metastore estão desativados. **Aceitar** | H2, H6 |
| `snappy-java` 1.1.10.8 (Spark) e 1.1.10.4 (bibliotecas do Hadoop no Hive) | CVE-2026-108106 / GHSA-q233-g92q-qxp6, CVE-2026-93451 / GHSA-gwq9-9ffj-mvrv | **Aceitar.** Substituição opcional: 1.1.10.9 (veja o backlog) | H1 |
| `lz4-java` 1.11.0 (Spark) | CVE-2026-106451 / GHSA-mcr4-qmvw-px4g | Tratamento de arquivos temporários; os serviços rodam com raízes somente leitura e `/tmp` privado. **Aceitar.** Substituição opcional: 1.11.4 (veja o backlog) | H3 |
| `commons-beanutils` 1.9.4, `guava` 22.0 / 27.0-jre / 32.0.1 (embutido) / 33.4.8 / 33.6.0 (todas as cópias), `json-smart` 2.5.0, `httpcore5` e `httpcore5-h2` 5.1.3, `aircompressor` 2.0.2, `commons-io` 2.8.0 (dentro do `velocity-engine-core`), `jline` 3.9.0 / 3.25.0 / 3.29.0, `spring-core` 5.3.39 (Hive) | commons-beanutils CVE-2025-48734 / GHSA-wxr5-93ph-8wr9; guava CVE-2026-102554 / GHSA-xxph-c9ww-hj94; json-smart CVE-2024-57699 / GHSA-pq2g-wx69-c263; httpcore5 CVE-2026-54399 / GHSA-hf6x-8p5f-cgmf; httpcore5-h2 CVE-2026-54428 / GHSA-v3jc-474w-2wm6; aircompressor CVE-2025-67721 / GHSA-vx9q-rhv9-3jvg; commons-io CVE-2024-47554 / GHSA-78wr-2p64-hpwj; jline-builtins CVE-2026-77422 / GHSA-r2xf-8xr9-62gw e CVE-2026-77423 / GHSA-2v9w-34q6-wpqx, jline-remote-telnet CVE-2026-56740 / GHSA-47qp-hqvx-6r3f e CVE-2026-56741 / GHSA-2r2c-cx56-8933; spring-core CVE-2025-41249 / GHSA-jmp9-x22r-554x | Bibliotecas transitivas do Hadoop, do Hive e do Spark atrás da rede interna (H1). **Aceitar** | H1 |
| Módulo `cloudfront` do AWS SDK dentro dos bundles (2.24.6 no Hive, 2.35.4 no Spark) | GHSA-443w-3rq3-5m5h | O S3A nunca chama o cliente do CloudFront. **Aceitar** | nenhuma |

**Gatilho de reavaliação:** o próximo aumento de versão do Spark ou do Hive, ou 90 dias a partir de 2026-12-11, o que vier primeiro.

Backlog, opcional e **não feito agora** (cada item só seria mantido se os smoke tests da tarefa 1.7 passarem): troca, sem outras mudanças, dos jars diretos do Jackson 2.21.2 pela 2.21.7 (levando o `jackson-datatype-jdk8` junto), `snappy-java` 1.1.10.9 e `lz4-java` 1.11.4. Não recomendados: um bundle de AWS SDK mais novo e uma sobrescrita do netty dentro do Spark.

## Status da verificação

### A. Verificado com Docker (fechou a tarefa 0.3)

Tudo verificado em 2026-12-11 com Docker Engine 29.10.2, Compose 5.8.1 e Buildx 0.39.1, baixando só pelos digests do `versions.env` (`docker pull <repo>:<tag>@sha256:<digest>`) e rodando containers descartáveis (`docker run --rm`):

1. O `docker buildx imagetools inspect` confere o digest travado das 14 entradas `*_IMAGE`, e cada uma lista linux/amd64 e linux/arm64.
2. `SPARK_IMAGE`: `java -version` informa `Temurin-21.0.13.1+2`; o `/opt/spark/jars` contém `hadoop-client-api-3.5.0.jar` e o `/opt/spark/RELEASE` diz "Spark 4.2.1 ... built for Hadoop 3.5.0"; o `command -v` não encontra `python`, `python3` nem `python3.x`, não existe arquivo chamado `python*` e o `dpkg -l` não lista pacote Python; o `/opt/spark/python` contém `pyspark/` e `lib/py4j-0.10.9.9-src.zip`, além de `lib/pyspark.zip`.
3. `HIVE_RUNTIME_BASE_IMAGE`: `java -version` informa `Temurin-21.0.13.1+2` sobre Ubuntu 24.04.5 LTS; o `bash` e o `/usr/bin/ps` estão presentes, o `envsubst` não (não é necessário: a configuração do metastore expande `${env.VAR}` por conta própria); a imagem roda como root (a tarefa 1.4 define um usuário `hive` não root).
4. `python --version` é 3.13.18 na `PYTHON_SLIM_IMAGE` e na `AIRFLOW_IMAGE` (onde `airflow version` é 3.4.0).
5. `SUPERSET_IMAGE`: Python 3.12.14 em `/app/.venv`; é o target de build `lean`: seus 160 pacotes não incluem nada do que o target `dev` acrescenta no Dockerfile da 6.1.0 (`requirements/development.txt`, o extra `postgres`, `mysqlclient`), por exemplo sem `psycopg2`, `mysqlclient` ou `pytest`. A tarefa 2.4 acrescenta os drivers do PostgreSQL e do Trino.

### B. Verificado quando a stack existir

1. O CPython 3.13.18 é o único Python da imagem do Spark já construída, funciona como `PYSPARK_PYTHON`, e uma UDF Python via Spark Connect informa 3.13 nos workers (tarefas 1.5, 1.7).
2. O conjunto de jars do Delta 4.4.1: uma sessão com `DeltaSparkSessionExtension` e `DeltaCatalog` sobe sem classes faltando (jars do kernel e do cliente UC), e create, insert, update e time travel funcionam; o `jackson-datatype-jdk8` 2.21.2 funciona com o Jackson 2.21.2 do Spark (tarefas 1.5, 1.7).
3. S3A com `hadoop-aws` 3.5.0, SDK 2.35.4 e analytics accelerator 1.3.1 contra o RustFS 1.0.7: acesso path-style, upload multipart, rename de diretório e os checksums de requisição padrão do SDK (tarefa 1.2).
4. O `storage-init` cria os buckets, o usuário da carga de trabalho e a policy dele no RustFS com a CLI `rc` 0.1.38 que vem na imagem (tarefa 1.2), e continua funcionando depois de uma atualização do `RUSTFS_IMAGE` (retestar a cada atualização). O rclone não faz parte desta verificação; seus usos candidatos estão nas tarefas 1.7 e 1.9.
5. Correção: o cliente Hive 2.3.10 embutido no Spark **não** funciona contra o Hive Metastore 4.2.1 (`CREATE DATABASE` funciona, ler uma tabela falha com `Invalid method name: 'get_table'`), como se descobriu ao construir as tarefas 1.4 e 1.5. Verificado pelo revisor em 2026-12-11, numa rede isolada sem saída para a internet, com a `POSTGRES_IMAGE` e as imagens Hive e Spark construídas: o schema inicializa (versão 4.2.0), o metastore fica saudável depois de um restart sem recriar o schema, e `CREATE DATABASE`, `CREATE TABLE`, `SHOW` e `DESCRIBE TABLE` (que chama `get_table`) funcionam pelos jars do cliente Hive 4.2.1 com o shim 4.1 (`/opt/hive-metastore-client`, `jars path`). Ainda em aberto: os critérios de runtime em nível de compose (tarefa 1.6), e tabelas particionadas e o transformador de metadados (metadata transformer) do Hive 4 (`CREATE`, `DESCRIBE EXTENDED`, `DROP`, novo `CREATE`) na tarefa 1.7. Também esperado, ainda não demonstrado: o metastore criando locations `s3a://` com o jar `HIVE_HADOOP_AWS_*` e o bundle do SDK no classpath (tarefa 1.4).
6. O Trino 484 lê e grava as tabelas Delta criadas pelo Delta 4.4.1 pelo metastore (tarefa 2.3).
7. As constraints do Airflow 3.4.0 para Python 3.13 resolvem junto com o `pyspark-client` 4.2.1 e o provider Docker (tarefa 3.1; só `uv lock`, sem precisar de Docker).
8. Backlog, só se a API `DeltaTable` um dia for adotada (o Delta Connect foi descartado na tarefa 1.5): a sobrescrita do `delta-spark` resolve junto com o `pyspark-client` sem instalar a distribuição completa `pyspark` (só `uv lock`, sem precisar de Docker).
9. Uma allowlist do wollomatic suficiente para o `DockerOperator` (criar, iniciar e aguardar containers, ler os logs e removê-los) e nada além disso (tarefa 3.2).
10. O `tpchgen-cli` gera arquivos Parquet idênticos byte a byte a cada execução (tarefa 4.1).

### C. Decisões e revisões em aberto

1. Delta Connect: **decidido na tarefa 1.5, não adotado; movido para o backlog.** O Python usa SQL pelo Spark Connect (`MERGE INTO`, `DESCRIBE HISTORY`, `RESTORE`, `OPTIMIZE`, `VACUUM`, `VERSION AS OF`); só a API Python `DeltaTable` pelo Spark Connect precisaria dele. Informação de backlog, jars candidatos que não estão no `versions.env` nem na imagem:
    - `io.delta:delta-connect-server_4.2_2.13:4.4.1` e `io.delta:delta-connect-common_4.2_2.13:4.4.1` (seus checksums não são registrados aqui: nada fora do `versions.env` declara checksum; seriam resolvidos e travados lá se o item do backlog for retomado);
    - dependências sem shading, só as versões (checksums a resolver se o item do backlog for retomado): `protobuf-java` 3.24.4, `grpc-protobuf` 1.62.2, `grpc-stub` 1.62.2, `javax.annotation-api` 1.3.2.
2. Unity Catalog 0.7.0 ou 0.8.0, e o restante das dependências de runtime do conector (`jackson-dataformat-xml` 2.21.7, `woodstox-core` 7.1.1, `stax2-api` 4.2.2, `antlr4` 4.13.1, `org.abego.treelayout.core` 1.0.3, `jackson-databind-nullable` 0.2.11) (tarefa 5.3).
3. Tamanho das imagens, medido nas imagens construídas (soma dos tamanhos das camadas, `docker history`): `flumendata.local/spark:<SPARK_VERSION>` cerca de 2,36 GB, dos quais o bundle do AWS SDK 686 MB, a camada do Python 463 MB (445 MB em disco pelo `du`), a distribuição do Spark 514 MB e os jars do cliente Hive 118 MB como camada (147 jars, 113 MB pelo `du`); `flumendata.local/hive:<HIVE_VERSION>` cerca de 1,12 GB, dos quais o bundle do AWS SDK 558 MB. Backlog: enxugar o bundle do SDK (686 MB e 558 MB) para os serviços que o S3A usa (S3, STS, credenciais) em vez do jar `bundle` com todos os serviços, se os testes do S3A (tarefa 1.2) e os smoke tests (tarefa 1.7) continuarem passando; exige um artefato próprio, travado por checksum, então é um desvio deliberado do artefato do Maven e não é feito por padrão.
4. Os riscos aceitos em [Notas de segurança e riscos aceitos](#notas-de-seguranca-e-riscos-aceitos), revistos na revisão de segurança completa (tarefa 5.2).

## Fontes

As fontes de cada entrada estão nos comentários do `versions.env`. Referências principais:

- Spark: [Docker Official Image `spark`](https://hub.docker.com/_/spark), [Dockerfile do `apache/spark-docker`](https://github.com/apache/spark-docker/blob/master/4.2.1/scala2.13-java21-ubuntu/Dockerfile), [POM do `spark-parent_2.13:4.2.1`](https://repo1.maven.org/maven2/org/apache/spark/spark-parent_2.13/4.2.1/spark-parent_2.13-4.2.1.pom)
- Hadoop: [POM do `hadoop-project:3.5.0`](https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-project/3.5.0/hadoop-project-3.5.0.pom), [POM do `hadoop-project:3.4.1`](https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-project/3.4.1/hadoop-project-3.4.1.pom)
- Delta: [release 4.4.1](https://github.com/delta-io/delta/releases/tag/v4.4.1); Unity Catalog: [release 0.7.0](https://github.com/unitycatalog/unitycatalog/releases/tag/v0.7.0), [release 0.8.0](https://github.com/unitycatalog/unitycatalog/releases/tag/v0.8.0)
- Python: [PySpark 4.2.1](https://pypi.org/project/pyspark/4.2.1/), [Airflow 3.4.0](https://pypi.org/project/apache-airflow/3.4.0/), [`delta-spark` 4.4.1](https://pypi.org/project/delta-spark/4.4.1/), [python-build-standalone 20261210](https://github.com/astral-sh/python-build-standalone/releases/tag/20261210)
- Ferramentas: [serviço de snapshot do Ubuntu](https://documentation.ubuntu.com/server/how-to/software/snapshot-service/), [snapshot.debian.org](https://snapshot.debian.org/), [Trivy air-gap](https://trivy.dev/docs/latest/advanced/air-gap/), [advisory do incidente do Trivy](https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23), releases do [hadolint](https://github.com/hadolint/hadolint/releases/tag/v2.16.1), [ShellCheck](https://github.com/koalaman/shellcheck/releases/tag/v0.12.0), [Trivy](https://github.com/aquasecurity/trivy/releases/tag/v0.77.0), [cosign](https://github.com/sigstore/cosign/releases/tag/v3.1.6), [Grype](https://github.com/anchore/grype/releases/tag/v0.122.1)
- Java: [advisory do OpenJDK de 2026-11-17](https://openjdk.org/groups/vulnerability/advisories/2026-11-17), [Docker Official Image `eclipse-temurin`](https://hub.docker.com/_/eclipse-temurin)
