# PostgreSQL

O PostgreSQL é o banco relacional da plataforma. Um único servidor abriga um banco e um role por serviço: o Hive Metastore, o Superset (profile `bi`), o Airflow (profile `orchestration`) e o Unity Catalog (profile `uc`, experimental). A imagem é travada como `POSTGRES_IMAGE` no `versions.env` (versão na [página de compatibilidade](../reference/compatibility.md)).

## Acesso

O PostgreSQL **nunca é publicado** no host. Os outros containers o alcançam como `postgres:5432` nas redes da stack, cada um entrando com o seu próprio role e uma senha scram-sha-256. As pessoas usam o `just psql`:

```bash
just psql
just psql -d metastore
just psql -d metastore -c '\dt'
```

O `just psql` roda o `psql` dentro do container como o superusuário `POSTGRES_USER`. Dentro do container a imagem confia em conexões pelo socket local, por isso nenhuma senha é pedida; qualquer outro cliente precisa de uma.

## Bancos e roles

| Banco | Role dono | Variável da senha | Usado por |
|---|---|---|---|
| `metastore` | `metastore` | `METASTORE_DB_PASSWORD` | Hive Metastore |
| `superset` | `superset` | `SUPERSET_DB_PASSWORD` | [Superset](superset.md) (profile `bi`) |
| `airflow` | `airflow` | `AIRFLOW_DB_PASSWORD` | [Airflow](airflow.md) (profile `orchestration`) |
| `unitycatalog` | `unitycatalog` | `UC_DB_PASSWORD` | [Unity Catalog](unity-catalog.md) (profile `uc`, experimental); criado a cada `just up`, vazio enquanto o profile está desligado |

O one-shot `postgres-init` os cria e os mantém alinhados com o `.env`. Ele roda a **cada** `just up`, como superusuário, com o script `conf/postgres/init-databases.sql`, e é idempotente. Cria os roles e bancos que faltam, redefine a senha de cada role para o valor do `.env`, faz cada role dono do próprio banco e revoga o acesso dos demais a ele. Trocar uma senha no `.env` exige, portanto, só o `just up` (`just up bi` para a `SUPERSET_DB_PASSWORD` e `just up orchestration` para a `AIRFLOW_DB_PASSWORD` e `just up uc` para a `UC_DB_PASSWORD`, porque um `just up` simples não recria o Superset, o Airflow nem o servidor do Unity Catalog; para a senha do superusuário, que é diferente, veja [Variáveis de ambiente](../configuration/environment.md)). As senhas dos serviços só são visíveis ao `postgres-init`, nunca ao container `postgres`. Os serviços que precisam de um banco esperam o one-shot com `condition: service_completed_successfully`.

## Armazenamento

Os dados ficam no volume nomeado `postgres-data`, montado em `/var/lib/postgresql`. É um volume, e não uma pasta sob o `DATA_DIR`, porque os arquivos pertencem ao usuário `postgres` da imagem e um bind mount deixaria no `DATA_DIR` arquivos que o seu usuário não consegue apagar. O `just down` o mantém; o `just clean --data` o apaga, junto com o metastore.

O container tem limite de 512 MiB e o servidor está ajustado a ele (`shared_buffers=128MB`, `max_connections=100`). O sistema de arquivos raiz é somente leitura. O healthcheck conecta por TCP de propósito: durante a inicialização do primeiro start, o entrypoint roda um servidor temporário que escuta só no socket, e isso não pode contar como saudável.

## Backup e restauração {#backup}

O banco `metastore` guarda a definição de todas as tabelas, então é ele que se deve copiar. Um dump em formato custom, com a stack no ar:

```bash
(umask 077; mkdir -p ~/flumendata-backup
 docker compose exec -T postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc metastore' > ~/flumendata-backup/metastore.dump)
```

O dump vai para fora do repositório, legível só por você (`umask 077`), porque guarda o seu catálogo. Ele não contém as senhas dos roles, que o `postgres-init` recria. Para restaurar numa stack no ar, pare antes os serviços que usam o banco, restaure como o role dono e suba de novo:

```bash
docker compose stop hive-metastore
docker compose exec -T postgres sh -c 'exec pg_restore -U metastore -d metastore --clean --if-exists --no-owner --exit-on-error' < ~/flumendata-backup/metastore.dump
just up
```

Isso restaura um dump feito na mesma versão do FlumenData, cuja versão de schema é a do metastore em execução. Não funciona para o dump de um schema de metastore mais antigo: o `--clean` não remove as tabelas que o schema mais novo acrescentou, e o metastore então se recusa a iniciar. Um metastore da 1.x precisa ser restaurado num banco `metastore` vazio antes do primeiro start do metastore, como descreve [Atualizando da 1.x](../getting-started/upgrade-from-1x.md).

Faça backup dos dados dos objetos (`$DATA_DIR/rustfs`) junto com o dump: uma tabela precisa dos dois.

Se você usa o Superset, o banco `superset` guarda seus usuários, conexões, datasets, gráficos e dashboards, e um dashboard não se reconstrói a partir das tabelas. Faça o dump do mesmo jeito, com `superset` no lugar de `metastore`:

```bash
(umask 077; mkdir -p ~/flumendata-backup
 docker compose exec -T postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc superset' > ~/flumendata-backup/superset.dump)
```

O dump guarda hashes de senha e as senhas das conexões de banco que você adicionou, criptografadas com a `SUPERSET_SECRET_KEY`, então mantenha-o tão privado quanto o `.env`. O `superset db upgrade` roda a cada `just up bi` e não tem volta: faça este dump antes de passar para uma versão mais nova do FlumenData.

Para restaurá-lo, pare o Superset, o único serviço que usa este banco, carregue o dump como o role dono e suba de novo:

```bash
docker compose --profile bi stop superset
docker compose exec -T postgres sh -c 'exec pg_restore -U superset -d superset --clean --if-exists --no-owner --exit-on-error' < ~/flumendata-backup/superset.dump
just up bi
```

O `--clean` substitui todas as tabelas do banco, então o que você mudou no Superset depois do dump se perde. Use um dump feito na mesma versão do FlumenData, pelo motivo dado acima para o metastore.

Se você usa o Airflow, o banco `airflow` guarda os usuários, as conexões, as variáveis e o histórico de cada execução. Os arquivos de DAG ficam em `dags/` e não fazem parte dele. Faça o dump do mesmo jeito, com `airflow` no lugar de `metastore`:

```bash
(umask 077; mkdir -p ~/flumendata-backup
 docker compose exec -T postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc airflow' > ~/flumendata-backup/airflow.dump)
```

O dump guarda hashes de senha e as senhas das conexões e as variáveis, criptografadas com a `AIRFLOW_FERNET_KEY`, então mantenha-o tão privado quanto o `.env` (e guarde a chave: sem ela os valores criptografados não podem ser lidos). O `airflow db migrate` roda a cada `just up orchestration` e não tem volta: faça este dump antes de passar para uma versão mais nova do FlumenData ([Airflow](airflow.md#upgrade)).

Para restaurá-lo, pare o Airflow, o único serviço que usa este banco, carregue o dump como o role dono e suba de novo:

```bash
docker compose --profile orchestration stop airflow
docker compose exec -T postgres sh -c 'exec pg_restore -U airflow -d airflow --clean --if-exists --no-owner --exit-on-error' < ~/flumendata-backup/airflow.dump
just up orchestration
```

O `--clean` substitui todas as tabelas do banco, então o que você mudou no Airflow depois do dump se perde. Use um dump feito na mesma versão do FlumenData, pelo motivo dado acima para o metastore.
