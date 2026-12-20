# Limitações conhecidas

Comportamentos da stack que podem surpreender, com o motivo e o que fazer em cada caso. Os dois primeiros itens podem interromper o trabalho ou deixar arquivos para trás, e o item dos pipelines pode deixar uma tabela desatualizada ou vazia sem erro.

| Limitação | Afeta | Resposta curta |
|---|---|---|
| [Dados locais pelo Spark Connect](#local-data) | `createDataFrame` e `VALUES` acima de 64 MiB; muitíssimas linhas estreitas | Carregue dados maiores por S3 e Parquet |
| [Bancos com `LOCATION` explícito](#explicit-location) | Drop, rename e recriação de tabelas gerenciadas | Crie bancos sem `LOCATION`, ou use tabelas externas |
| [Tabelas criadas antes da tarefa 1.7](#pre-1-7-tables) | Rename e `TRUNCATE` | Copie a tabela, ou aceite que ela não pode ser renomeada nem truncada |
| [`just test` numa stack ocupada](#busy-stack-tests) | Sessões Spark de outras pessoas | Rode numa stack ociosa, ou com `-m "not large"` |
| [Pipelines que transformam um dataset de origem (SPARK-62332)](#pipelines-dependency) | Reexecuções do Declarative Pipelines no Spark 4.2.x e 4.3.0 | Use `select` no lugar de `withColumn`, e mantenha `withColumnRenamed`, `na.*`, `to`, `withWatermark` e chamadas parecidas fora de fluxos que leem outro dataset do pipeline |
| [Achados na imagem de testes](#tests-image-findings) | Scan de vulnerabilidades | Aceitos, com condições |
| [Achados na imagem do JupyterLab](#jupyterlab-image-findings) | Scan de vulnerabilidades | Aceitos, com condições; não clone repositórios não confiáveis |
| [Superset: a coluna de número de linha e os mapas](#superset-display) | A tabela de resultados do SQL Lab e gráficos sobre mapa | Cosmético: os dados não são afetados; nada a fazer |
| [Achados na imagem do Superset](#superset-image-findings) | Scan de vulnerabilidades | Aceitos, com condições; mantenha as proteções do Superset e não adicione results backend nem tipos especiais de conexão |
| [Achados na imagem do Airflow](#airflow-image-findings) | Scan de vulnerabilidades | Aceitos, com condições; mantenha a proteção de login, o container selado e as DAGs em que você confia |
| [Unity Catalog (experimental)](#unity-catalog) | Profile `uc` | Desligado por padrão; só pelo Spark, o Trino e o Superset não o enxergam, permissões não aplicadas no armazenamento |

## Dados locais pelo Spark Connect {#local-data}

Os dados que você monta no cliente (`spark.createDataFrame(frame_pandas)`, uma lista Python, ou SQL com uma lista longa de `VALUES`) viajam até o driver do Spark Connect e ficam no heap de 1280 MB dele, que todas as sessões compartilham. Um envio custa cerca de **8 vezes o seu tamanho** em heap enquanto é carregado.

O que a stack faz:

- O `spark.sql.session.localRelationSizeLimit` é de 64 MiB. Uma relação local maior é rejeitada antes de qualquer carga, com o erro `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`, e o driver continua no ar.
- O limite conta bytes, mas o custo em heap cresce também com as linhas (cerca de 100 bytes por linha). Milhões de linhas estreitas podem esgotar o heap mesmo abaixo de 64 MiB: uma única coluna `int64` com cerca de quatro milhões de linhas, apenas 32 MB, já basta.
- Quando o heap acaba, o driver sai (`ExitOnOutOfMemoryError`) e o Docker reinicia o `spark-connect`. **Todas as sessões passam a falhar com `SESSION_NOT_FOUND`** e os clientes precisam reconectar.
- Um cliente pode aumentar o limite na própria sessão (`spark.conf.set("spark.sql.session.localRelationSizeLimit", ...)`). É uma proteção contra acidentes, não uma fronteira de segurança, e aumentá-lo traz de volta o risco de reinício acima.

O que fazer: coloque os dados maiores no RustFS e leia de lá. Grave arquivos Parquet ou Delta com qualquer ferramenta que fale S3 (um job, o `rclone`, o upload do console) e leia com `spark.read.parquet("s3a://lakehouse/...")`. O caminho de volta tem outro limite: os resultados passam pelo mesmo driver compartilhado, e o `spark.driver.maxResultSize` é de 512 MiB de resultados serializados por ação, então um `collect()`, `toPandas()` ou `show()` maior é abortado. Agregue no cluster e traga de volta só o resumo, ou grave os resultados grandes no S3 e leia de lá.

## Bancos com LOCATION explícito {#explicit-location}

Um banco criado com `CREATE DATABASE name LOCATION 's3a://...'` não ganha tabelas gerenciadas que funcionem. O Spark registra o caminho da tabela como `<location do banco>/<tabela>`, enquanto o Hive Metastore escolhe `<warehouse>/<banco>.db/<tabela>` para o diretório da tabela, e o Spark não tem como dar ao banco uma location gerenciada separada. Num banco **sem** `LOCATION` explícito os dois coincidem e tudo funciona. O transformador de metadados foi desligado para corrigir o caso geral ([ADR-002](../adr/0002-hive-metastore-catalog.md)); este caso é uma limitação da versão do Hive, e três testes `xfail` estritos em `tests/test_04_catalog.py` a registram.

Num banco assim:

| Operação numa tabela gerenciada | O que acontece |
|---|---|
| `DROP TABLE` | A tabela some do catálogo, mas os arquivos continuam no bucket |
| `ALTER TABLE ... RENAME TO` | A tabela renomeada aparece vazia; os arquivos de dados não são apagados e ficam no caminho antigo |
| `CREATE TABLE` de novo com um nome descartado | Bloqueado pelos arquivos que sobraram: o Delta falha com `DELTA_CREATE_TABLE_WITH_NON_EMPTY_LOCATION`, o Parquet com `LOCATION_ALREADY_EXISTS` |

Criar, ler, inserir, atualizar, apagar linhas, `OPTIMIZE` e `VACUUM` funcionam normalmente.

### Alternativas

- **Crie bancos sem `LOCATION`.** O `CREATE DATABASE sales` coloca as tabelas em `s3a://lakehouse/warehouse/sales.db/`, e drop, rename e recriação funcionam.
- **Ou use tabelas externas** com location explícita na tabela: `CREATE TABLE sales.orders USING delta LOCATION 's3a://lakehouse/sales/orders'`. Uma tabela externa nunca é movida nem apagada pelo catálogo. O `DROP TABLE` remove só o registro, então, para recomeçar, você apaga os arquivos por conta própria, como abaixo.

### Recuperando um CREATE bloqueado

Os arquivos que sobraram estão em `<location do banco>/<tabela>/`. Descubra a location do banco numa sessão Spark (`DESCRIBE DATABASE sales`) e apague tudo sob esse caminho com uma ferramenta S3 e a chave de workload. Os comandos abaixo rodam a `S3_CLI_IMAGE` travada (rclone) na rede de clientes, leem as credenciais de workload do `.env` para variáveis de ambiente (sem arquivo de configuração) e exigem a stack no ar. Troque `lakehouse/sales/orders/` pelo seu bucket e caminho.

```bash
export RCLONE_CONFIG_FD_ACCESS_KEY_ID="$(sed -n 's/^S3_ACCESS_KEY=//p' .env)"
export RCLONE_CONFIG_FD_SECRET_ACCESS_KEY="$(sed -n 's/^S3_SECRET_KEY=//p' .env)"
fd_rclone() {
  docker run --rm --user 65534:65534 --network flumendata_net \
    -e RCLONE_CONFIG_FD_TYPE=s3 -e RCLONE_CONFIG_FD_PROVIDER=Other \
    -e RCLONE_CONFIG_FD_ENDPOINT=http://rustfs:9000 -e RCLONE_CONFIG_FD_NO_CHECK_BUCKET=true \
    -e RCLONE_CONFIG_FD_ACCESS_KEY_ID -e RCLONE_CONFIG_FD_SECRET_ACCESS_KEY \
    "$(sed -n 's/^S3_CLI_IMAGE=//p' versions.env)" "$@"
}
fd_rclone lsf -R fd:lakehouse/sales/orders/
fd_rclone delete --dry-run fd:lakehouse/sales/orders/
```

Liste primeiro (`lsf`), depois rode `delete --dry-run` e confira que cada arquivo citado é mesmo um que você quer remover: o `delete` não tem desfazer, e a chave de workload pode apagar objetos em qualquer bucket de `S3_BUCKETS`. Rode o próximo bloco no mesmo shell, só depois de conferir a saída acima:

```bash
fd_rclone delete fd:lakehouse/sales/orders/
unset RCLONE_CONFIG_FD_ACCESS_KEY_ID RCLONE_CONFIG_FD_SECRET_ACCESS_KEY; unset -f fd_rclone
```

A última linha tira as credenciais do seu shell. Depois disso, o `CREATE TABLE` com o mesmo nome volta a funcionar. O console do RustFS, autenticado como root, apaga os mesmos objetos à mão.

## Tabelas criadas antes da tarefa 1.7 {#pre-1-7-tables}

Antes de o transformador de metadados ser desligado (tarefa 1.7), o metastore guardava as tabelas gerenciadas do Spark como externas. Uma tabela assim recusa o `ALTER TABLE ... RENAME TO` com o erro "New location ... already exists" e, quando recusa, mantém todos os dados. Ela também recusa o `TRUNCATE TABLE` (`CANNOT_TRUNCATE_EXTERNAL_TABLE`). Uma stack criada a partir desta versão não tem tabelas assim; você só as encontra num metastore restaurado de uma instalação mais antiga, por exemplo a de uma instalação 1.x ([Atualizando da 1.x](../getting-started/upgrade-from-1x.md)). Para renomear uma, crie a nova tabela com `CREATE TABLE ... AS SELECT` e descarte a antiga.

## Rodando os testes numa stack ocupada {#busy-stack-tests}

O `just test` roda contra a stack que está no ar. O módulo `large` dele (`tests/test_90_large_data.py`) move dezenas a centenas de MB pelo driver compartilhado do Spark Connect, envia uma carga perto do limite e deixa o driver chegar perto do máximo do heap; ele também coloca cerca de 2,9 GB em cache, o que enche a memória de armazenamento do executor que todas as sessões compartilham. Numa stack que outras pessoas estão usando, isso pode atrasar as consultas delas ou, no pior caso, reiniciar o driver e encerrar as sessões.

Rode o `just test` numa stack ociosa. Se a stack estiver em uso, pule o módulo:

```bash
just test -m "not large"
```

A suíte cria objetos só sob o prefixo `fdsmoke/` e em bancos chamados `fdsmoke_*`, e os remove, então não mexe nos seus dados. Veja [Testes e CI](../development/testing.md).

## Pipelines que transformam um dataset de origem (SPARK-62332) {#pipelines-dependency}

No Spark Declarative Pipelines (o exemplo do `just pipeline-run`), um fluxo que lê outro dataset do mesmo pipeline e depois aplica chamadas como `withColumn`, `withColumnRenamed`, qualquer método `na.*`, `to` ou `withWatermark` (entre outras) perde a dependência desse dataset quando o pipeline roda de novo. A tabela de destino pode então ficar desatualizada ou vazia, **e nenhum erro é emitido**; um dry run não mostra isso. O problema é o [SPARK-62332](https://issues.apache.org/jira/browse/SPARK-62332), aberto em 2026-12-15, e afeta o Spark 4.2.x e 4.3.0.

O exemplo medallion em `pipelines/` chama `withColumn` (`pipelines/medallion/transformations/bronze.py`), mas só em dados locais criados com `createDataFrame`, nunca em outro dataset do pipeline, então não é afetado. Se você escrever seu próprio pipeline, use `select` no lugar de `withColumn` (o contorno indicado na issue) e mantenha as outras chamadas fora dos fluxos que leem outro dataset do pipeline até o problema ser corrigido. Se não puder evitar uma delas, confira a tabela de destino depois de uma reexecução.

## Atrás do gateway {#gateway}

Comportamentos do gateway Caddy (profile `gateway`, [Acesso remoto](../getting-started/remote-access.md#gateway)).

- **As UIs do Spark funcionam só pelo gateway.** No modo gateway, todo papel do Spark escreve os links sob o `/spark` relativo (`spark.ui.reverseProxyUrl`), que só o gateway serve. A UI do master acessada diretamente (porta 8080 do loopback) ou por um túnel SSH aparece sem estilos e os links dela respondem 404. Use `https://<PUBLIC_HOST>:8443/spark/` neste modo. O History Server é servido em `/history/` e não é afetado.
- **Sem bloqueio para o usuário do gateway, e uma senha errada custa CPU.** A autenticação basic do Caddy não tem limite de tentativas. A senha (`GATEWAY_PASSWORD`) é longa e aleatória; não a troque por uma curta. Cada senha errada custa uma verificação bcrypt (custo 10); o limite de CPU do `caddy` (`GATEWAY_CPUS`, padrão 1) restringe o efeito a um gateway mais lento.
- **O JupyterLab também não tem limite de tentativas de login** (porta 8447 e porta 8888). Mantenha a senha dele aleatória ou uma frase longa (o `just jupyter-password` exige 16 caracteres ou mais).
- **O Superset, o Airflow e as UIs do Spark dividem uma origem de navegador** (`https://<PUBLIC_HOST>:8443`), então um script em um deles pode agir com a sua sessão nos outros. O JupyterLab, o Trino e o console do RustFS têm origens próprias. Risco aceito, registrado no [ADR-008](../adr/0008-remote-access.md).
- **Os clientes digitam o `PUBLIC_HOST`.** O gateway não reescreve o cabeçalho `Host`, e o Superset e o Airflow aceitam só `localhost`, um endereço IP ou o `PUBLIC_HOST` (senão, 400). O certificado nomeia `localhost`, `gateway` e `PUBLIC_HOST`; `127.0.0.1` não é um nome dele.
- **A porta 443 não foi testada.** O `GATEWAY_PORT=443` muda só o lado do host do mapeamento (o container continua com 8443), e isso não foi experimentado.
- **A rede Docker é tão confiável quanto antes.** O gateway autentica o que vem da LAN. Um container da rede de clientes continua alcançando o Spark Connect e o Trino sem token e com qualquer nome de usuário do Trino.

## Achados aceitos na imagem de testes {#tests-image-findings}

O scan de vulnerabilidades da imagem `tests` aponta pacotes do Debian que ainda não têm correção (`mount` e `nsenter` do util-linux, `infocmp` do ncurses, SQLite, bibliotecas do systemd, Perl e outros). Eles são aceitos sob a condição rígida **H7**: a imagem roda só sob demanda e só pelo serviço Compose `tests` (`just test`, seu equivalente documentado em Compose, ou o cliente do quickstart exatamente como escrito, nunca com flags extras no `run`, como `-p`, `-v`, `--user`, `--cap-add`, `--privileged` ou `--network`), com sessões interativas executando só o código do próprio operador, como usuário não-root, apenas na rede de clientes, sem porta publicada, com sistema de arquivos raiz somente leitura, sem capabilities e com `no-new-privileges`, e não executa nenhuma das ferramentas afetadas. As exceções valem só para essa imagem. Publicar uma porta, montar o socket do Docker, adicionar uma capability ou rodá-la como root as reabre. A tabela de riscos aceitos, com os identificadores e a data de reavaliação, está na [página de compatibilidade](compatibility.md).

## Achados aceitos na imagem do JupyterLab {#jupyterlab-image-findings}

O scan de vulnerabilidades da imagem `jupyter` aponta pacotes do Debian que ainda não têm correção: os mesmos da imagem de testes (util-linux, ncurses, SQLite, bibliotecas do systemd, Perl, acl, dpkg) mais `git`, `libcurl` e `libexpat`, que a imagem instala para o jupyterlab-git e o terminal. Eles são aceitos sob a condição rígida **H8**: a porta é publicada só porque toda requisição exige a senha; o container roda como o usuário do host (nunca root) apenas na rede de clientes, com sistema de arquivos raiz somente leitura, sem capabilities e com `no-new-privileges`; e a imagem não tem nenhum arquivo setuid. As exceções valem só para essa imagem. Adicionar uma capability, montar o socket do Docker ou rodar como root as reabre.

O que isso pede de você, porque o código dos notebooks e do terminal roda com as permissões do container:

- **Não clone repositórios não confiáveis no JupyterLab, e não faça merge, pull nem `git fast-import` de conteúdo em que você não confia.** Os achados do `git` só são alcançáveis assim: `git clone --recurse-submodules` de um servidor de um atacante (CVE-2026-111760), merge ou pull de conteúdo do atacante (CVE-2026-105437), `git fast-import` de dados do atacante (CVE-2026-114466).
- Não entregue entrada não confiável (bancos de dados, arquivos compactados) ao `sqlite3`, ao Perl nem ao `infocmp`, e não processe XML não confiável (os módulos `xml` do Python usam a cópia própria do expat do CPython, que tem as mesmas CVEs).

O pior resultado realista é o mesmo de um usuário de notebook autenticado: código rodando no container (limite de memória de 1 GiB) com a chave S3 de workload (leitura e escrita no lakehouse) e a capacidade de executar jobs no cluster pelo Spark Connect. A tabela de riscos aceitos está na [página de compatibilidade](compatibility.md).

## Superset: a coluna de número de linha e os mapas {#superset-display}

Duas coisas na interface do Superset parecem quebradas e não estão, ou não vale a pena consertar:

- **A coluna de número de linha da tabela de resultados do SQL Lab aparece vazia.** A tabela preenche essa coluna avaliando uma string no navegador, e a Content-Security-Policy do Superset não permite isso (`script-src` sem `unsafe-eval`, que é também a política padrão do próprio Superset). As linhas e os valores não são afetados. O FlumenData mantém a política porque é ela que também impede o navegador de carregar qualquer coisa de fora do servidor do Superset.
- **Mapas ficam sem tiles de fundo.** A política deixa o navegador carregar imagens, scripts e fontes só do próprio servidor do Superset, então os serviços de mapa que o Superset costuma usar para o fundo (Mapbox, OpenStreetMap, Carto) não são acessados, nem o pixel de estatísticas de uso que o Superset enviaria ao seu fabricante. Gráficos que desenham sobre um mapa mostram os dados sobre um fundo em branco. O próprio Superset nunca chama a internet, e nada é baixado em tempo de execução. Permitir um serviço de tiles significa alterar o `TALISMAN_CONFIG` em `conf/superset/superset_config.py`, o que abre o navegador para esse terceiro.

## Achados aceitos na imagem do Superset {#superset-image-findings}

O scan de vulnerabilidades da imagem `superset` (Debian 12, a base da imagem oficial) reporta pacotes que ainda não têm correção no Debian 12: as bibliotecas MIT Kerberos, `curl`, SQLite, zlib, OpenLDAP, ncurses, bibliotecas do systemd, `dpkg`, `acl`, `gzip` e `perl-base`, e alguns pacotes Python que o Superset 6.1.0 não deixa subir de versão (`msgpack`, `pyarrow`, e as cópias de `wheel` e `jaraco.context` dentro do `setuptools`). Alguns wheels ainda trazem cópias próprias de bibliotecas que o scanner não enxerga: o driver do PostgreSQL (libpq, OpenSSL, Kerberos, OpenLDAP), o `apsw` (SQLite) e o `pyarrow` (libcurl, OpenSSL). Eles são aceitos sob a condição rígida **H9**, que diz que o código por trás de cada achado não é alcançado enquanto o Superset roda como foi entregue. As exceções valem só para essa imagem, e a tabela completa, com os identificadores e o motivo de cada linha, está na [página de compatibilidade](compatibility.md#achados-do-trivy-aceitos-nas-imagens-construidas).

O que isso pede de você, em palavras simples, porque adicionar qualquer item abaixo põe em uso código que os achados supõem parado:

- **Mantenha toda requisição autenticada.** O Superset é publicado em `BIND_ADDRESS` só porque nenhuma página funciona sem login. Não torne dashboards públicos e mantenha o autocadastro desligado.
- **Mantenha as proteções das conexões.** Não desligue o `PREVENT_UNSAFE_DB_CONNECTIONS` (ele impede que usuários apontem uma conexão para um arquivo SQLite) e deixe o upload de arquivos desligado.
- **Adicione só os tipos de conexão que existem.** A conexão Trino provisionada e o banco de metadados PostgreSQL são tudo o que ele usa. Não adicione conexões que rodam sobre o `apsw` (Google Sheets `gsheets://`, `shillelagh+safe://`, `metricflow://`): elas usam uma cópia do SQLite que nenhuma linha cobre.
- **Não adicione results backend nem Redis.** Os caches do Superset ficam na memória, e é por isso que os achados de `msgpack` e `pyarrow` nunca recebem dados de fora do processo.
- **Não configure Kerberos, LDAP, SAML nem OAuth.** Os achados nas bibliotecas de Kerberos e LDAP supõem que ninguém as negocie.
- **Mantenha desligada a configuração de cabeçalhos de proxy** (`ENABLE_PROXY_FIX`): ela confiaria no cabeçalho vindo de todo container. O modo gateway (`just gateway-on`) usa uma regra mais estreita, um `ProxyFix` que vale só para requisições cujo par TCP é o endereço fixo do gateway, e o Superset não publica porta nesse modo.
- **Não rode o container como root, não adicione capabilities nem monte o socket do Docker.**

A imagem não tem compilador, `pip`, `uv` nem pacote `-dev`, e o build falha se sobrar um arquivo setuid ou o script `dpkg-source`, então não há nada para você remover.

## Achados aceitos na imagem do Airflow {#airflow-image-findings}

O scan de vulnerabilidades da imagem `airflow` (Debian 13, a base que a Apache publica) aponta 45 achados HIGH (em 2026-12-19; eram 43 em 2026-12-16, antes de a base de vulnerabilidades acrescentar dois achados do SQLite FTS5), nenhum CRITICAL, em 18 pacotes Debian que ainda não têm correção: as bibliotecas MIT Kerberos, util-linux, ncurses, SQLite, as bibliotecas do systemd, acl, dpkg, expat, `gpgv`, `perl-base` e mais alguns. O build já remove 85 pacotes de que nada aqui precisa (`git`, `curl`, `wget`, OpenSSH, `sudo`, a CLI do Docker, o GnuPG, os clientes de banco, compiladores e headers), o que levou o primeiro scan de 516 achados a estes. Eles são aceitos sob a condição rígida **H10**: a porta é publicada só porque toda requisição exige o login; o container roda como uid 50000 (nunca root) na rede de clientes e na `internal` (compartilhada só com o `docker-socket-proxy`), com sistema de arquivos raiz somente leitura, sem capabilities, com `no-new-privileges` e sem o socket do Docker; e a imagem não tem pip, uv nem arquivo setuid. As exceções valem só para essa imagem, e a tabela completa, com os identificadores e o motivo de cada linha, está na [página de compatibilidade](compatibility.md#achados-do-trivy-aceitos-nas-imagens-construidas).

O que isso pede de você:

- **Mantenha toda requisição autenticada, e mantenha a proteção de login.** O Airflow é publicado em `BIND_ADDRESS` só porque nenhuma página funciona sem login. Não troque pelo login padrão do Airflow 3 (ele guarda as senhas em texto puro), não adicione um papel anônimo e não edite `conf/airflow/flumendata_auth.py`: o serviço se recusa a iniciar sem ele.
- **Quem pode adicionar uma DAG é administrador.** Uma DAG é código com os direitos do serviço e o ambiente do container (a senha do banco, a chave Fernet). Não passe entrada não confiável (bancos SQLite, XML, arquivos compactados) para código numa DAG: os achados em SQLite e expat supõem que ninguém o faça.
- **Mantenha o container selado.** Não o rode como root, não adicione capabilities, não publique outra porta e não monte o socket do Docker.
- **Não configure Kerberos, LDAP nem OAuth.** Os achados nas bibliotecas Kerberos supõem que ninguém as negocie.
- **Mantenha desligada a configuração de cabeçalhos de proxy** enquanto a porta 8085 estiver publicada; só o gateway pode ser esse proxy, e o modo gateway (`just gateway-on`) liga a confiança e remove a porta juntos.
- **Leia os avisos de segurança do Airflow à mão.** O scan vê pacotes Debian, não as bibliotecas Python do Airflow e dos providers, então uma vulnerabilidade publicada nelas só aparece na página de segurança do Apache Airflow (<https://security.apache.org/projects/airflow/>) e nos registros de CVE, antes de uma nova versão mover o lock.

## Unity Catalog (experimental) {#unity-catalog}

O profile `uc` é uma prova de conceito e o Hive Metastore continua sendo o catálogo ([Unity Catalog](../services/unity-catalog.md), [ADR-012](../adr/0012-unity-catalog.md)). Dentro do profile:

- **O Trino e o Superset não o enxergam.** `uc` não é um catálogo do Trino (`Catalog 'uc' not found`), e o Superset lê só pelo Trino. Use o Spark Connect.
- **Tabelas gerenciadas só são lidas pelo catálogo.** São tabelas Delta gerenciadas pelo catálogo (reader versão 3), e o Delta bloqueia o acesso a elas por caminho: registrar uma no Hive Metastore pelo Spark falha com `DELTA_PATH_BASED_ACCESS_TO_CATALOG_MANAGED_TABLE_BLOCKED`, então ela não pode ser registrada ali para o Trino. O `register_table` do próprio Trino está desligado nesta stack, então o Trino não foi testado num caminho gerenciado. Para dar os dados ao Trino, copie-os com `CREATE TABLE spark_catalog... AS SELECT`, ou use uma tabela externa e registre a location dela no Hive Metastore. Leia esse registro pelo catálogo `delta_ro` do Trino, somente leitura, e escreva a tabela só pelo `uc`: uma tabela externa também comita por `_delta_log/_staged_commits/`, e a regra é um escritor por tabela.
- **Crie tabelas gerenciadas sem `LOCATION`.** O servidor escolhe o caminho em `s3://lakehouse/uc/`.
- **Crie tabelas externas só em `s3://lakehouse/uc-external/`.** O servidor recusa um caminho fora de qualquer external location, mas aceita por engano um na raiz gerenciada `s3://lakehouse/uc/`: não o use.
- **Uma tabela gerenciada apagada libera os arquivos cerca de três minutos depois**, quando o worker de limpeza do servidor roda. Os arquivos de uma tabela externa nunca são tocados.
- **O catálogo não tem schema `default`**, e o `DROP SCHEMA` precisa de `CASCADE` quando o schema tem tabelas.
- **As permissões não são aplicadas no armazenamento.** O servidor envia só o endpoint (`static-key-vending=endpoint-only`) e o Spark mantém a própria chave S3 de workload, então quem tem essa chave lê todos os objetos, seja qual for a regra do Unity Catalog.
- **Não há autorização.** A API não tem login: só a rede `cluster` a protege, ela nunca é publicada e o gateway nunca a roteia. Ligar a autorização exige uma chave de assinatura estável, tokens para o healthcheck, o bootstrap e o Spark, e um provedor de identidade externo para tokens por usuário; nada disso está configurado.
- **Achados na imagem.** O scan da imagem `unitycatalog` aponta 8 achados HIGH em jars do classpath do próprio servidor (Jackson, guava, snappy-java), aceitos sob a condição rígida **H13**: só rede interna, nenhuma porta publicada, sem rota pelo gateway. A tabela está na [página de compatibilidade](compatibility.md#achados-do-trivy-aceitos-nas-imagens-construidas). Publicar a porta ou roteá-la pelo gateway os reabre.
