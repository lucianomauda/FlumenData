# Atualizando da 1.x

O FlumenData 2.0 substitui toda a stack da 1.x: o MinIO vira RustFS, o banco do metastore ganha um role próprio, e a CLI `flumen` e o Makefile viram receitas do [`just`](https://github.com/casey/just). Não existe upgrade in-place. Você instala a 2.0 ao lado da 1.x, leva para ela as duas coisas que guardam seus dados (o banco do metastore e os objetos do bucket), confere se suas tabelas são lidas e só então aposenta a 1.x. Até esse momento a 1.x fica intocada, e você pode voltar atrás; o último passo, [Aposente a 1.x](#retire-1x), remove os dados do MinIO, o volume do banco e o checkout, e lista o que deixa de propósito.

## O que muda {#what-changes}

| | 1.x | 2.0 |
|---|---|---|
| Linha de comando | `flumen` / `make`, tiers 0 a 3 | receitas `just`, um único `compose.yaml` com profiles |
| Nome do projeto Compose | `flumendata` | `flumendata` (o mesmo: veja o aviso abaixo) |
| Containers | `flumen_postgres`, `flumen_minio`, `flumen_hive_metastore`, ... | `<projeto>-<serviço>-1`, sem nomes fixos |
| Redes | `flumendata_default` | `flumendata_net` (cliente) e `flumendata_cluster` (engine) |
| Armazenamento de objetos | MinIO em 9000 (API) e 9001 (console) | RustFS em 9000 (API) e 9001 (console) |
| Dados do MinIO | `$DATA_DIR/minio/<bucket>` | RustFS: `$DATA_DIR/rustfs` |
| PostgreSQL | publicado em 5432; um banco `POSTGRES_DB` (padrão `flumendata`) guarda o metastore, mais o `superset` | não publicado; bancos e roles `metastore`, `superset`, `airflow`, `unitycatalog` |
| Notebooks, SQL, BI | JupyterLab, Trino e Superset nos tiers mais altos | O JupyterLab sobe com o núcleo ([JupyterLab](../services/jupyterlab.md)); o Trino com `just up sql` ([Trino](../services/trino.md)); o Superset com `just up bi` ([Superset](../services/superset.md)) |
| Credenciais | padrões fixos no `.env.example` | segredos aleatórios gerados no `.env` pelo `just init` |
| Buckets | `lakehouse` (tabelas) e `storage` (staging) | `lakehouse`, `storage`, `spark-events`, `bench` |
| Warehouse | `s3a://lakehouse/warehouse` | `s3a://lakehouse/warehouse` (o mesmo) |

Como o bucket e o caminho do warehouse são os mesmos, as localizações de tabela gravadas no metastore continuam válidas e nada precisa ser reescrito, a não ser que você tenha mudado `MINIO_BUCKET` na 1.x (veja [Localização das tabelas](#table-locations)).

!!! warning "Mesmo nome de projeto e mesmas portas"
    A 1.x e a 2.0 usam o nome de projeto Compose `flumendata` e, por padrão, publicam as portas 9000, 9001 e 8080. Nunca rode as duas ao mesmo tempo. Pare a 1.x primeiro e não execute `just down` nem `just clean` da 2.0 enquanto a 1.x ainda estiver no ar: com o mesmo nome de projeto, o Compose trata os containers da 1.x como órfãos e os remove.

Os passos abaixo são iguais no WSL2, no Linux instalado direto na máquina e em um servidor headless (via SSH). Tudo é executado em um shell no host que roda o Docker. Deixe o checkout da 1.x onde está e instale a 2.0 em um **diretório novo**: o `.env` da 1.x tem outros nomes de variável e senhas padrão fracas, e o `just init` nunca sobrescreve um `.env` existente.

Nos comandos, `~/FlumenData-1x` é o seu checkout da 1.x e `~/flumendata-1x-backup` é onde ficam os backups. Use os seus caminhos.

## 1. Pare a 1.x {#stop-1x}

A partir do checkout da 1.x:

```bash
cd ~/FlumenData-1x
make down
docker ps --filter name=flumen_
```

`make down` equivale a `python3 flumen down`. O segundo comando não pode listar nenhum container. O `down` remove containers e redes e mantém os volumes e o `$DATA_DIR`, que é o que você quer. A partir de agora, não execute nenhum comando `clean` ou `cleanup` da 1.x.

## 2. Faça o backup da 1.x {#back-up}

Você precisa do banco do metastore (ele conhece todos os bancos e tabelas) e dos objetos do bucket `lakehouse` (os dados). Os objetos são copiados no [passo 5](#copy-objects); aqui você faz o dump do PostgreSQL. Suba só o PostgreSQL da 1.x, faça o dump e remova o container dele de novo (o volume de dados fica):

```bash
(umask 077; mkdir -p ~/flumendata-1x-backup)
cd ~/FlumenData-1x
POSTGRES_PORT=127.0.0.1:5432 docker compose -f docker-compose.tier0.yml up -d --wait --pull never postgres
(umask 077; docker exec flumen_postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > ~/flumendata-1x-backup/metastore.dump)
(umask 077; docker exec flumen_postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc superset' > ~/flumendata-1x-backup/superset.dump)
docker exec -i flumen_postgres pg_restore -l < ~/flumendata-1x-backup/metastore.dump | head -n 5
docker compose -f docker-compose.tier0.yml down
```

O dump é feito pelo próprio container da 1.x, então o `pg_dump` tem a mesma versão do servidor da 1.x. As variáveis `POSTGRES_USER` e `POSTGRES_DB` são lidas dentro do container (na 1.x o banco é `flumendata`, a menos que você tenha mudado `POSTGRES_DB`). A linha com `pg_restore -l` lista o início do dump para provar que ele é legível.

Dois detalhes protegem o banco da 1.x enquanto ele está no ar. A 1.x publica o PostgreSQL em todas as interfaces com as credenciais padrão públicas, então `POSTGRES_PORT=127.0.0.1:5432` o publica só no loopback deste host (qualquer conta local ainda consegue acessá-lo, e o container dele é removido de novo no fim; o volume fica). O `--pull never` faz o Compose usar a imagem que a 1.x já baixou, em vez de baixar uma tag de novo. O `umask 077` deixa os dumps legíveis só pelo seu usuário.

O banco `superset` guarda dashboards e usuários do Superset. O Superset está de volta na 2.0 (`just up bi`, veja [Superset](../services/superset.md)), mas começa com um banco `superset` novo e vazio e não lê esse dump: seus dashboards da 1.x não são trazidos, e este guia não tem um procedimento para isso. Guarde o arquivo só se quiser consultar seus dashboards antigos. O `superset.dump` contém hashes de senha e as senhas de conexão das suas fontes de dados, cifradas com a chave padrão do Superset da 1.x, que é pública: trate-o como segredo e apague-o ou mova-o para um armazenamento protegido quando a migração terminar (veja [Aposente a 1.x](#retire-1x)). Qualquer outro banco que você tenha criado à mão no PostgreSQL da 1.x não faz parte da 2.0: faça o dump do mesmo jeito (`pg_dump -Fc <nome>`) e guarde.

## 3. Instale a 2.0 {#install}

Siga a [Instalação](installation.md) em um diretório novo, mas pare depois do `just init` e do build: ainda não rode `just up`. Resumindo:

```bash
cd ~/FlumenData
just init
just build stack
```

O `just init` grava um `.env` novo com segredos aleatórios. O `just build stack` constrói as imagens da stack, para que o primeiro `just up` não precise construí-las. Se a porta 9000 ou 9001 estiver ocupada por outra coisa neste host, mude `RUSTFS_API_PORT` e `RUSTFS_CONSOLE_PORT` no `.env` (veja [Variáveis de ambiente](../configuration/environment.md)).

Se a 2.0 usa o mesmo diretório de dados da 1.x e o `just init` falha no `chmod 700` do diretório `notebooks` dele, a 1.x deixou esse diretório com dono root: rode antes o bloco de `chown` de [Aposente a 1.x](#retire-1x) e depois o `just init` de novo.

## 4. Restaure o metastore {#restore-metastore}

Suba só o PostgreSQL, deixe o one-shot `postgres-init` criar o role e o banco `metastore` e restaure o dump da 1.x nesse banco vazio antes de o Hive Metastore ter iniciado alguma vez:

```bash
docker compose up -d --wait postgres
docker compose run --rm --no-deps postgres-init
docker compose exec -T postgres pg_restore -U metastore -d metastore --no-owner --exit-on-error < ~/flumendata-1x-backup/metastore.dump
docker compose exec -T postgres psql -U metastore -d metastore -Atc 'SELECT "SCHEMA_VERSION" FROM "VERSION"'
```

A restauração roda como o próprio role `metastore`, e o `--no-owner` faz todas as tabelas restauradas pertencerem a esse role, como o serviço espera. O último comando imprime a versão do schema da 1.x. Ela é mais antiga que a exigida pela 2.0, e isso não é problema: o entrypoint do Hive Metastore executa `schematool -initOrUpgradeSchema` a cada inicialização, o que atualiza um schema antigo e não faz nada quando o schema já está atual. Ele nunca recria um schema que já existe.

!!! warning "Restaure antes da primeira inicialização"
    A restauração tem de vir antes do primeiro `just up`. Depois que o Hive Metastore cria o próprio schema no banco `metastore`, restaurar um dump da 1.x por cima falha: o script de upgrade antigo para com `relation "CATALOG_PARAMS" already exists` e o metastore não sobe. A opção `--clean` do `pg_restore` não resolve isso. Se você já rodou `just up`, esvazie o banco antes (isso apaga só o metastore, que você está substituindo):

    ```bash
    docker compose stop hive-metastore
    just psql -c 'DROP DATABASE metastore WITH (FORCE)'
    docker compose run --rm --no-deps postgres-init
    ```

    Depois execute de novo o comando de restauração acima.

## 5. Suba a 2.0 e copie os objetos {#copy-objects}

Suba a stack. O metastore atualiza o schema restaurado enquanto inicia:

```bash
just up
docker compose logs hive-metastore | grep -E 'Upgrading from|Metastore schema is ready' | tail -n 2
docker compose exec -T postgres psql -U metastore -d metastore -Atc 'SELECT "SCHEMA_VERSION" FROM "VERSION"'
```

O log mostra as etapas do upgrade e a última consulta imprime a nova versão do schema. As tabelas já estão registradas, mas o bucket ainda está vazio. Os objetos são copiados com o `rclone`, da mesma imagem travada (`S3_CLI_IMAGE` no `versions.env`) que as [Limitações conhecidas](../reference/known-limitations.md#explicit-location) usam. As credenciais viajam em variáveis de ambiente, não em arquivo de configuração, e nunca aparecem em uma linha de comando.

O diretório de dados do MinIO não é composto de arquivos comuns: ele precisa ser servido por um MinIO. Suba o seu MinIO antigo **sozinho**, a partir da imagem que a própria 1.x usa, na rede de cliente da 2.0 e sem publicar nenhuma porta, para que ele não conflite com o RustFS na 9000. A imagem dele não está mais disponível no Docker Hub, então confirme que você a tem antes de continuar e não a remova até a migração ser verificada. A imagem é lida da configuração do seu checkout da 1.x (o que estava em uso), e não deduzida das tags locais, e um MinIO mais novo não pode tocar nesses dados: uma versão mais nova pode migrar o formato em disco e tornar o rollback impossível.

Cole o bloco abaixo em um shell que você possa manter aberto e leia a saída de cada verificação. Nada nele encerra o shell: se uma verificação falhar, pare e corrija antes de executar o próximo bloco.

```bash
cd ~/FlumenData
OLD_ENV="$HOME/FlumenData-1x/.env"
d="$(cd ~/FlumenData-1x && sed -n 's/^DATA_DIR=//p' .env | head -n 1)"
d="${d/#\~/$HOME}"
OLD_DATA="$(cd ~/FlumenData-1x && realpath -m -- "$d")"
OLD_MINIO_IMAGE="$(cd ~/FlumenData-1x && docker compose -f docker-compose.tier0.yml config --images | grep minio)"
echo "1.x data:  $OLD_DATA/minio"
echo "1.x image: $OLD_MINIO_IMAGE"
ls "$OLD_DATA/minio"
docker image inspect --format '{{.Id}}' "$OLD_MINIO_IMAGE"
```

O `ls` deve listar os diretórios de bucket da 1.x (`lakehouse`, `storage`, ...), e o `docker image inspect` deve imprimir um ID de imagem. Se um dos dois falhar ou não imprimir nada, **pare aqui**: o caminho ou a imagem está errado (um `DATA_DIR` vazio no `.env` da 1.x, um `DATA_DIR` relativo a outro diretório, ou uma imagem que foi removida). Não execute o próximo bloco até os dois funcionarem. Depois suba o MinIO:

```bash
export MINIO_ROOT_USER="$(sed -n 's/^MINIO_ROOT_USER=//p' "$OLD_ENV")"
export MINIO_ROOT_PASSWORD="$(sed -n 's/^MINIO_ROOT_PASSWORD=//p' "$OLD_ENV")"
docker run -d --pull never --name flumendata-minio-1x --network flumendata_net \
  -e MINIO_ROOT_USER -e MINIO_ROOT_PASSWORD \
  --mount type=bind,src="$OLD_DATA/minio",dst=/data "$OLD_MINIO_IMAGE" server /data
```

Usa-se `--mount` em vez de `-v` porque ele falha quando o caminho de origem não existe, enquanto o `-v` criaria em silêncio um diretório vazio pertencente ao root. O `--pull never` faz o Docker usar só a imagem local.

O MinIO grava arquivos próprios de controle dentro do diretório de dados enquanto roda, então o diretório não fica byte a byte igual depois; os objetos não são alterados. Agora defina uma função auxiliar que roda o `rclone` com dois remotes, `old` (MinIO) e `new` (RustFS, com a chave de workload do `.env` novo, que tem acesso de escrita aos buckets de `S3_BUCKETS`), e copie:

```bash
export RCLONE_CONFIG_OLD_ACCESS_KEY_ID="$MINIO_ROOT_USER"
export RCLONE_CONFIG_OLD_SECRET_ACCESS_KEY="$MINIO_ROOT_PASSWORD"
export RCLONE_CONFIG_NEW_ACCESS_KEY_ID="$(sed -n 's/^S3_ACCESS_KEY=//p' .env)"
export RCLONE_CONFIG_NEW_SECRET_ACCESS_KEY="$(sed -n 's/^S3_SECRET_KEY=//p' .env)"
fd_rclone() {
  docker run --rm --user 65534:65534 --network flumendata_net \
    -e RCLONE_CONFIG_OLD_TYPE=s3 -e RCLONE_CONFIG_OLD_PROVIDER=Minio \
    -e RCLONE_CONFIG_OLD_ENDPOINT=http://flumendata-minio-1x:9000 \
    -e RCLONE_CONFIG_OLD_ACCESS_KEY_ID -e RCLONE_CONFIG_OLD_SECRET_ACCESS_KEY \
    -e RCLONE_CONFIG_NEW_TYPE=s3 -e RCLONE_CONFIG_NEW_PROVIDER=Other \
    -e RCLONE_CONFIG_NEW_ENDPOINT=http://rustfs:9000 -e RCLONE_CONFIG_NEW_NO_CHECK_BUCKET=true \
    -e RCLONE_CONFIG_NEW_ACCESS_KEY_ID -e RCLONE_CONFIG_NEW_SECRET_ACCESS_KEY \
    "$(sed -n 's/^S3_CLI_IMAGE=//p' versions.env)" "$@"
}
fd_rclone lsd old:
for b in lakehouse storage; do
  fd_rclone copy "old:$b" "new:$b" --stats-one-line -v
  fd_rclone check "old:$b" "new:$b"
done
```

O `lsd` lista os buckets do MinIO antigo. O `copy` não apaga nada em nenhum dos lados, então você pode executá-lo de novo; o `check` compara os dois lados e deve terminar com `0 differences found`. A opção `NO_CHECK_BUCKET` impede o rclone de tentar criar buckets, o que a chave de workload não pode fazer: os buckets são criados pelo `just up`. Se a sua 1.x tinha outros buckets, acrescente os nomes em `S3_BUCKETS` no `.env`, rode `just up` de novo (o one-shot `storage-init` os cria e amplia a política do workload) e copie-os do mesmo modo.

Quando todas as cópias estiverem conferidas, remova o MinIO temporário e apague do seu shell as credenciais e a função auxiliar:

```bash
docker rm -f flumendata-minio-1x
unset MINIO_ROOT_USER MINIO_ROOT_PASSWORD
unset RCLONE_CONFIG_OLD_ACCESS_KEY_ID RCLONE_CONFIG_OLD_SECRET_ACCESS_KEY
unset RCLONE_CONFIG_NEW_ACCESS_KEY_ID RCLONE_CONFIG_NEW_SECRET_ACCESS_KEY
unset -f fd_rclone
```

Execute o mesmo bloco se algum comando acima falhar, antes de tentar de novo: um MinIO temporário esquecido na `flumendata_net` bloqueia o `just down`. Depois disso, cole os blocos anteriores de novo para recomeçar de um estado limpo.

## 6. Localização das tabelas {#table-locations}

Liste onde o metastore acha que os dados estão. A imagem do Hive não traz o script `metatool`, então o comando executa a classe diretamente:

```bash
fd_metatool() {
  docker compose run --rm --no-deps -T --entrypoint /bin/bash hive-metastore -c \
    'export HADOOP_CLASSPATH="/opt/hive/conf:/opt/hive/lib/*"; exec /opt/hadoop/bin/hadoop jar /opt/hive/lib/hive-standalone-metastore-server-*.jar org.apache.hadoop.hive.metastore.tools.metatool.HiveMetaTool "$@"' metatool "$@"
}
fd_metatool -listFSRoot 2>&1 | grep -A5 'Listing FS Roots'
```

Com a configuração padrão da 1.x você vê localizações como `s3a://lakehouse/warehouse/<banco>.db`. Elas já coincidem com a 2.0 e você pode ir para o próximo passo.

Se o bucket ou o caminho do warehouse da 1.x eram diferentes (por exemplo, você tinha definido `MINIO_BUCKET=mydata`), copie esse bucket para `lakehouse` (`fd_rclone copy old:mydata new:lakehouse`, no [passo 5](#copy-objects), antes do bloco de limpeza, enquanto o MinIO antigo e o `fd_rclone` ainda existem) e reescreva as localizações. A opção `-dryRun` só mostra o que mudaria; `-serdePropKey path` reescreve também a propriedade `path` que o Spark guarda em cada tabela:

```bash
fd_metatool -updateLocation s3a://lakehouse s3a://mydata -serdePropKey path -dryRun 2>&1 | grep -E '^(old|Found)'
fd_metatool -updateLocation s3a://lakehouse s3a://mydata -serdePropKey path 2>&1 | grep -E '^Updated'
docker compose restart hive-metastore
```

O metastore lê as novas localizações do banco na próxima inicialização. Os logs do Delta usam caminhos relativos, então os arquivos em si não precisam de mudança.

## 7. O que muda para tabelas criadas na 1.x {#old-tables}

Leitura, inserção, atualização, time travel e `OPTIMIZE` funcionam como antes. Duas limitações do metastore da 2.0 se aplicam ao que a 1.x criou; ambas estão descritas em [Limitações conhecidas](../reference/known-limitations.md):

- **Tabelas gerenciadas da 1.x não podem ser renomeadas nem truncadas.** O metastore da 1.x gravava as tabelas criadas pelo Spark como `EXTERNAL`. Elas mantêm esse tipo, então `ALTER TABLE ... RENAME TO` é recusado com `New location ... already exists` e nada muda, e `TRUNCATE TABLE` também é recusado. Veja as [Limitações conhecidas](../reference/known-limitations.md#pre-1-7-tables). Para renomear ou converter uma tabela, copie-a com `CREATE TABLE novo USING DELTA AS SELECT * FROM antiga` para um banco sem `LOCATION` e remova a antiga.
- **Bancos criados com `LOCATION` explícito** (a documentação da 1.x fazia isso: `CREATE DATABASE x LOCATION 's3a://lakehouse/warehouse/x.db'`) mantêm o comportamento descrito em [Bancos com LOCATION explícito](../reference/known-limitations.md#explicit-location): o `DROP` de uma tabela gerenciada deixa os arquivos, um rename lê vazio, e recriar um nome removido fica bloqueado até você apagar os arquivos que sobraram. Leitura e escrita funcionam. Crie bancos novos sem `LOCATION`.

## 8. Verifique {#verify}

Abra uma sessão Spark pelo Spark Connect como no [Início rápido](quickstart.md) e execute:

```python
spark.sql("SHOW DATABASES").show()
spark.sql("SHOW TABLES IN quickstart").show()
spark.sql("SELECT count(*) FROM quickstart.customers").show()
spark.sql("DESCRIBE HISTORY quickstart.customers").show()
```

Troque `quickstart` e `customers` por um banco e uma tabela seus. O `SHOW DATABASES` deve listar todos os bancos da 1.x, a contagem deve bater com a que você tinha, e o `DESCRIBE HISTORY` (ou `VERSION AS OF 1`) mostra que o histórico do Delta veio junto. Depois rode os smoke tests na stack ociosa:

```bash
just test
```

Os testes escrevem só em `fdsmoke/` e em bancos chamados `fdsmoke_*`, então não mexem nas suas tabelas. Não apague nada da 1.x antes de tudo isso passar.

## 9. Volte atrás (rollback) {#roll-back}

!!! warning "A 1.x fica exposta na rede"
    A 1.x publica seus serviços em todas as interfaces do host, com as senhas padrão, que são públicas. Faça o rollback só em um host cuja rede você confie e pare a 1.x de novo (`make down`) assim que não precisar mais dela.

Nenhum dos passos acima altera o volume do PostgreSQL da 1.x (`flumen_postgres_data`) nem os arquivos do bucket em `$DATA_DIR/minio`. Para voltar:

```bash
cd ~/FlumenData
just down
cd ~/FlumenData-1x
make up
```

O `just down` remove os containers da 2.0 e mantém os dados dela. O `make up` (ou `python3 flumen up`) sobe a 1.x como antes. A 2.0 mantém os próprios dados (`$DATA_DIR/rustfs` e o volume `postgres-data`), então você pode tentar de novo depois: `just clean --data` apaga tudo (e todos os outros volumes nomeados da 2.0) quando quiser recomeçar do zero, **inclusive os seus notebooks** em `$DATA_DIR/notebooks`.

## 10. Aposente a 1.x {#retire-1x}

Faça isto só depois de a 2.0 estar verificada ([passo 8](#verify)) e de você ter decidido não voltar. Não há como desfazer. O MinIO antigo é uma versão antiga com vulnerabilidades conhecidas e roda como root, e o checkout da 1.x guarda senhas padrão, então não mantenha nada disso por mais tempo do que o necessário.

```bash
cd ~/FlumenData-1x
OLD_MINIO_IMAGE="$(docker compose -f docker-compose.tier0.yml config --images | grep minio)"
d="$(sed -n 's/^DATA_DIR=//p' .env | head -n 1)"
d="${d/#\~/$HOME}"
OLD_DATA="$(realpath -m -- "$d")"
echo "$OLD_MINIO_IMAGE" "$OLD_DATA/minio"
ls -ld "$OLD_DATA/minio"
```

As linhas acima imprimem o que está para ser removido: leia antes de continuar. Se `OLD_DATA` estiver vazio ou o `ls` não achar o diretório, pare aqui e corrija os valores. Rode o próximo bloco no mesmo shell, só se a saída acima for a que você espera:

```bash
docker image rm "$OLD_MINIO_IMAGE"
docker volume rm flumen_postgres_data
[ -n "$OLD_DATA" ] && [ -d "$OLD_DATA/minio" ] && sudo rm -rf "$OLD_DATA/minio"
```

O `docker volume rm` falha enquanto algum container usar o volume, que é o resultado seguro. Os arquivos do MinIO pertencem ao root, então removê-los exige `sudo`; a guarda pula o `rm` quando o caminho está vazio ou não existe.

O passo 10 deixa algumas coisas de propósito. Mantenha `$OLD_DATA/notebooks`: os seus notebooks da 1.x estão lá, e o JupyterLab da 2.0 lê `DATA_DIR/notebooks`. Se o `DATA_DIR` da 2.0 é o mesmo diretório, eles já estão no lugar; senão, copie-os para o `DATA_DIR/notebooks` da 2.0. O JupyterLab roda como `HOST_UID`, então arquivos gravados pela 1.x como outro usuário (por exemplo root) precisam ser entregues a você antes: veja o bloco abaixo, que resolve o caminho como este passo faz. Se o `DATA_DIR` da 2.0 é o mesmo diretório da 1.x e a 1.x deixou `notebooks` pertencente ao root, o `just init` (passo 3) falha no `chmod 700`: nesse caso rode o bloco abaixo **antes** do `just init`. O `just clean --data` apaga esse diretório, então copie para outro lugar o que quiser guardar antes de usá-lo. Os volumes da 1.x `flumen_spark_conf`, `flumen_spark_ivy`, `flumen_spark_work`, `flumen_spark_logs` e `flumen_superset_home`, e as imagens da 1.x (`flumendata/hive`, `flumendata/spark`, `flumendata/jupyterlab`, `flumendata/superset`, `trinodb/trino`, `postgres`), guardam caches, logs e configuração que a 2.0 não usa, e os dados do Superset estão no backup do [passo 2](#back-up). O `docker volume ls --filter name=flumen_` e o `docker image ls` mostram tudo isso; remova por nome com `docker volume rm` e `docker image rm` quando quiser o espaço em disco de volta.

```bash
cd ~/FlumenData-1x
d="$(sed -n 's/^DATA_DIR=//p' .env | head -n 1)"
d="${d/#\~/$HOME}"
NB="$(realpath -m -- "$d")/notebooks"
ls -ld "$NB"
[ -d "$NB" ] && sudo chown -R "$(id -u):$(id -g)" "$NB"
```

Leia antes a linha do `ls`: ela precisa ser o diretório de notebooks que você quer manter. Se a 2.0 usa outro `DATA_DIR`, copie os arquivos para o diretório `notebooks` dele e rode o mesmo `chown` nesse caminho.

Depois apague os backups quando não precisar mais deles (o `superset.dump` guarda segredos, então não o mantenha por mais tempo do que os dados do Superset que ele protege) e, por último, o checkout da 1.x junto com o `.env` dele. **Se o `DATA_DIR` do `.env` da 1.x apontar para dentro do checkout** (por exemplo `./data`), mova antes para fora dele os `notebooks` e tudo o mais que você quiser guardar: o `rm -rf ~/FlumenData-1x` apaga tudo o que está debaixo dele.

```bash
rm -rf ~/flumendata-1x-backup
cd ~
rm -rf ~/FlumenData-1x
```

Se você usou outro caminho para os backups ou para o checkout, use o seu.

## Próximos passos {#next-steps}

- [Início rápido](quickstart.md): uma primeira sessão na 2.0.
- [JupyterLab](../services/jupyterlab.md), [Trino](../services/trino.md) e [Superset](../services/superset.md): as ferramentas de notebook, SQL e BI da 2.0, que substituem as da 1.x.
- [Arquitetura](architecture.md): o que roda onde na 2.0.
- [Limitações conhecidas](../reference/known-limitations.md): as duas limitações que valem para tabelas antigas.
