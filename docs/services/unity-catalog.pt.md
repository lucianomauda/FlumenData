# Unity Catalog (experimental)

!!! warning "Experimental, desligado por padrão, fora do caminho do lakehouse"
    O profile `uc` é uma prova de conceito. O Hive Metastore é, e continua sendo, o catálogo do Spark, do Trino, do Superset, do Airflow e dos testes. O Trino e o Superset não leem o Unity Catalog, as permissões dele não são aplicadas onde os dados estão e a autorização dele não está configurada. O go/no-go e as evidências estão no [ADR-012](../adr/0012-unity-catalog.md): a recomendação é **no-go como catálogo padrão da 2.0**. Use o profile para experimentar o catálogo pelo Spark, não para guardar dados de que você precisa em outro lugar.

O Unity Catalog OSS é um catálogo com nomes de três níveis (`catálogo.schema.tabela`) e uma API REST própria. No FlumenData ele roda como um servidor extra ao lado da stack principal e só é usado pelo Spark Connect. O Hive Metastore ([Hive Metastore](hive.md)) continua funcionando ao lado dele, na mesma sessão. As versões estão na [página de compatibilidade](../reference/compatibility.md).

## Como subir

```bash
just up uc
just up uc sql
```

O `just up uc` sobe o núcleo mais o servidor e, na primeira vez, constrói a imagem dele (`flumendata.local/unitycatalog:<UNITYCATALOG_VERSION>`, a partir de `images/unitycatalog`). Ele só retorna quando o servidor está saudável, isto é, a API responde e o catálogo `uc` existe. O `just up uc sql` acrescenta o Trino, que continua sem conseguir ler o Unity Catalog (veja [Limites](#limits)). O `just init` gera os dois segredos de que o profile precisa, e o `just down` o derruba; os dados dele ficam no PostgreSQL e no RustFS.

## Como ele roda {#how-it-runs}

| Aspecto | Valor |
|---|---|
| Imagem | `flumendata.local/unitycatalog:<UNITYCATALOG_VERSION>`, construída pelo `just build` a partir de `images/unitycatalog` (`pull_policy: never`); os jars do servidor upstream sobre o runtime Temurin 21 da imagem do Hive; usuário não-root `uc` (uid 10005) |
| Porta | 8080 (API REST), **nunca publicada** no host e **não roteada pelo gateway** |
| Rede | Só `cluster`: o Spark Connect, o driver e os executors chegam nele como `unity-catalog:8080`; um container cliente (JupyterLab, os testes, o Airflow) não tem rota até ele e passa pelo Spark Connect |
| Metadados | O banco e o role `unitycatalog` no PostgreSQL, criados pelo `postgres-init`; o schema é criado e atualizado pela etapa `--upgrade-schema` do próprio servidor a cada início |
| Armazenamento | Tabelas gerenciadas em `s3://lakehouse/uc/`, tabelas externas em `s3://lakehouse/uc-external/`, no RustFS, com a chave S3 de workload (`S3_ACCESS_KEY`, `S3_SECRET_KEY`), nunca as chaves root |
| Bootstrap | Um `uc-bootstrap` idempotente que o Compose roda como hook `post_start` do container cada vez que o `up` o inicia ou recria: a credencial de storage `rustfs`, as external locations `lakehouse` e `lakehouse-external` e o catálogo `uc` (raiz `s3://lakehouse/uc`) |
| Classpath | `images/unitycatalog/classpath-amd64.txt` e `classpath-arm64.txt` (sha256 e nome de cada jar, na ordem do classpath upstream; uma lista por arquitetura porque um jar nativo difere), a da plataforma em construção instalada como `/opt/unitycatalog/classpath.txt`; o build falha quando os jars extraídos diferem dela, e o servidor inicia com essa ordem |
| Healthcheck | Uma chamada real à API: a lista de catálogos responde 200 e contém `uc` (`FD_UC_CATALOG`) |
| Hardening | `cap_drop: ALL`, `no-new-privileges`, sistema de arquivos raiz somente leitura, `/tmp` em tmpfs de 64 MB |
| Memória | Limite de 1 GiB, heap de 512 MB; veja [Memória](#memory) |

O bootstrap não é um serviço one-shot, o que foge da convenção do ADR-005: ele precisa da API do servidor, então nada poderia depender dele, e o `up --wait` trata como erro um one-shot terminado que ninguém consome ([ADR-012](../adr/0012-unity-catalog.md), "Desvio do ADR-005"). Como hook, isso tem três consequências.

- Se ele falhar, o `just up` falha e a linha de erro está na saída do `up` (não no `just logs unity-catalog`; a saída de um hook que termina bem não é mostrada). Depois do primeiro início bem-sucedido o container não aparece como não saudável, porque o catálogo persiste no PostgreSQL. No primeiro início de todos, sem catálogo ainda, o healthcheck também não passa.
- Ele roda só quando o `up` inicia ou recria o container. Um segundo `up` que encontra o container rodando e saudável não o roda de novo, então repetir o `just up uc` não repete um bootstrap que falhou (testado: depois de um hook que falha, o mesmo `up` de novo devolveu 0 em segundos e não rodou o hook). Para repetir, force o reinício: `docker compose --profile uc up -d --wait --force-recreate unity-catalog`. Ele recria o servidor e inicia de novo os `postgres-init` e `storage-init`, que são idempotentes; acrescente `--no-deps` para recriar só o servidor. Uma mudança no ambiente do hook, por exemplo uma chave S3 rotacionada, muda a configuração do serviço, então o `just up uc` recria o container e o hook roda.
- Ele não roda de novo quando o Docker reinicia o container sozinho.

A chave S3 de workload fica só no ambiente do hook, não na configuração do container nem no processo do servidor; o servidor guarda o segredo cifrado no PostgreSQL.

A imagem pega os jars do servidor upstream em tempo de build, num estágio de build sem rede. Depois de uma mudança de `UNITYCATALOG_IMAGE` no `versions.env`, regenere as duas listas com o `scripts/uc-classpath.sh`, revise o diff (ele mostra quais jars mudaram) e reconstrua com `just build unitycatalog`. O script é uma ferramenta de manutenção (do version-researcher), como os auxiliares de `scripts/ci/`: não tem receita `just`, cria containers da imagem travada para cada plataforma sem iniciá-los (`docker create --platform`, `docker cp`) e não precisa de emulação, então dá o mesmo resultado em qualquer máquina. No arm64 o build escolhe a lista arm64; essa lista foi conferida contra o manifest arm64 da imagem travada, mas um build arm64 ainda não foi executado (ele precisa de um host arm64 ou de um emulador), então só o `linux/amd64` está testado.

## O que o protege

A autorização está desligada (`server.authorization=disable` em `conf/unitycatalog/server.properties`): a API não tem login. O que a protege é a rede. Só containers da rede `cluster` alcançam a porta 8080, nada é publicado no host e o gateway não a roteia. Quem colocar um processo nessa rede, ou abrir uma sessão do Spark Connect, lê e altera o catálogo. O próprio Spark Connect não tem autenticação, então alcançá-lo já significa isso ([Acesso remoto](../getting-started/remote-access.md)). Vale o mesmo num host WSL2, numa máquina Linux bare-metal e num servidor headless na LAN: o servidor nunca é alcançável a partir de outra máquina, a não ser por uma sessão do Spark Connect, que os clientes da LAN com o token do gateway também têm ([H13](../reference/compatibility.md)). No próprio host do Docker, qualquer processo local alcança o endereço do container na rede bridge, como acontece com o Hive Metastore: o loopback e as redes bridge protegem contra outros computadores, não contra outros usuários ([Acesso remoto](../getting-started/remote-access.md)).

Ligar a autorização não é só mudar uma configuração aqui: exige uma chave de assinatura estável, um token para o healthcheck, o bootstrap e o catálogo do Spark, e um provedor de identidade OAuth externo para tokens por usuário. Os detalhes estão na seção de autenticação do [ADR-012](../adr/0012-unity-catalog.md).

## Usar pelo Spark Connect

A configuração do cluster não menciona o Unity Catalog, então o catálogo padrão continua sendo o `spark_catalog` (Hive Metastore e Delta). A sessão declara o catálogo por conta própria:

```python
spark.conf.set("spark.sql.catalog.uc", "io.unitycatalog.spark.UCSingleCatalog")
spark.conf.set("spark.sql.catalog.uc.uri", "http://unity-catalog:8080")
spark.conf.set("spark.sql.catalog.uc.token", "")

spark.sql("CREATE SCHEMA IF NOT EXISTS uc.demo")
spark.sql("CREATE TABLE uc.demo.t (id BIGINT, v STRING) USING delta")
spark.sql("INSERT INTO uc.demo.t VALUES (1, 'a'), (2, 'b')")
spark.sql("SELECT * FROM uc.demo.t").show()
```

O jar do conector (`unitycatalog-spark_4.3_2.13`, fixado no `versions.env`) está sempre na imagem do Spark e não faz nada até uma sessão registrar um catálogo. O `token` é vazio porque a autorização está desligada. A sessão é uma sessão normal do Spark Connect ([Apache Spark](spark.md)), por exemplo a partir de um notebook no JupyterLab.

- **Nomes.** Use três níveis: `uc.<schema>.<tabela>`. O `spark_catalog` continua sendo o padrão, e o `SHOW CATALOGS` lista o `uc` só depois de a sessão tê-lo usado. Uma mesma consulta pode juntar `uc.demo.t` com uma tabela do Hive Metastore.
- **Tabelas gerenciadas.** `CREATE TABLE uc.<schema>.<t> (...) USING delta` **sem `LOCATION`**: o servidor escolhe o caminho em `s3://lakehouse/uc/__unitystorage/`. Não dê `LOCATION` a uma tabela gerenciada.
- **Tabelas externas.** Crie-as só em `s3://lakehouse/uc-external/`, a external location feita para elas. Um caminho fora de qualquer external location é recusado (`S3 bucket configuration not found`). O servidor aceita por engano uma tabela na raiz gerenciada `s3://lakehouse/uc/`: não use esse caminho.
- **Schemas.** O catálogo `uc` não tem schema `default`. O `DROP SCHEMA` precisa de `CASCADE` quando o schema tem tabelas.
- **Operações.** `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `DESCRIBE HISTORY`, `VERSION AS OF`, `OPTIMIZE`, `RESTORE`, `VACUUM`, `ALTER TABLE ... ADD COLUMNS` e `saveAsTable` funcionam. Como no resto da stack, as escritas em tabelas Delta passam pelo Spark Connect ([ADR-003](../adr/0003-spark-delta-connect.md)).
- **Estado.** A credencial, as locations e o catálogo sobrevivem a `just down` e `just up`.

## Variáveis {#variables}

| Variável | Onde | Notas |
|---|---|---|
| `UC_DB_PASSWORD` | `.env` | Senha do role `unitycatalog`; gerada pelo `just init` (`scripts/gen-secrets.sh`), nunca um valor padrão |
| `UC_CREDENTIAL_ENCRYPTION_KEY` | `.env` | 32 bytes aleatórios em base64; cifra o segredo S3 que o servidor guarda no PostgreSQL. Gerada pelo `just init`. O Compose a repassa ao servidor como `UC_SERVER_CREDENTIAL_ENCRYPTION_KEY`. Trocá-la torna ilegível o segredo guardado até o próximo `just up uc` guardá-lo de novo (a reexecução do bootstrap foi testada; uma troca de chave de ponta a ponta, não), e credenciais que você criou à mão no catálogo, por exemplo uma de STS, precisam ser criadas de novo ([Variáveis de ambiente](../configuration/environment.md#rotating-secrets)) |
| `FD_UC_CATALOG` | `compose/uc.yaml`, bloco do serviço (o hook o herda) | Nome do catálogo, `uc`; o healthcheck o exige e o bootstrap o cria |
| `FD_UC_STORAGE_ROOT`, `FD_UC_EXTERNAL_ROOT` | `compose/uc.yaml`, bloco do hook | Raiz gerenciada `s3://lakehouse/uc` e raiz externa `s3://lakehouse/uc-external` |
| `FD_UC_HOST`, `FD_UC_PORT` | bloco do serviço (o healthcheck e o hook os leem) | Onde eles alcançam a API; padrão `127.0.0.1` e `8080` |
| `FD_UC_JAVA_OPTS` | container do servidor | Opções da JVM; o padrão é `-Xms256m -Xmx512m` mais tetos para metaspace (192m), code cache (64m) e memória direta (128m) |
| `FD_UC_SKIP_SCHEMA_UPGRADE` | container do servidor | `true` pula a etapa do schema; só para depuração |

Só os dois segredos `UC_*` vão no `.env`. O servidor lê toda variável de ambiente chamada `UC_<CHAVE>` como uma das suas configurações, então as variáveis do próprio FlumenData usam o prefixo `FD_UC_` e o entrypoint as remove do ambiente antes de iniciar a JVM. Os nomes `FD_UC_*` são definidos no `compose/uc.yaml`; um valor no `.env` não tem efeito, porque o `.env` só é usado para interpolação. No `environment:` do serviço `unity-catalog` vão `FD_UC_JAVA_OPTS`, `FD_UC_SKIP_SCHEMA_UPGRADE`, `FD_UC_HOST`, `FD_UC_PORT` e `FD_UC_CATALOG` (o hook herda o ambiente do serviço, como o `docker exec`); no `environment:` do hook `post_start` vão as raízes do bootstrap (`FD_UC_STORAGE_ROOT`, `FD_UC_EXTERNAL_ROOT`) e as configurações S3. A imagem lê `FD_UC_JAVA_OPTS`, `FD_UC_SKIP_SCHEMA_UPGRADE`, `FD_UC_HOST` e `FD_UC_PORT`, mas o `compose/uc.yaml` não os define. A variante STS da credencial (um role ARN e um endpoint STS) não é oferecida pelo bootstrap; a receita da sondagem está no [ADR-012](../adr/0012-unity-catalog.md).

O servidor lê as configurações de `conf/unitycatalog/` (`server.properties`, `hibernate.properties`, `server.log4j2.properties`), montado somente leitura; uma edição vale com `docker compose restart unity-catalog`. As que importam: `server.managed-table.enabled=true`, `server.iceberg-table.enabled=false`, `server.storage-cleanup.initial-delay=PT1M` e `server.s3-compatible-storage.static-key-vending=endpoint-only`.

## Memória {#memory}

Medido no host de desenvolvimento com `docker stats` e o `memory.peak` do cgroup:

| Medição | Ocioso | Depois de usar | Limite |
|---|---|---|---|
| Execuções de exploração | 328 a 358 MiB | 357 a 408 MiB; pico do cgroup cerca de 500 MiB (com cache de páginas) | 1 GiB |
| Execução do QA (`just up uc sql`, `just test -m "not large"`) | 360 MiB | 364 MiB depois da suíte; pico do cgroup 387100672 bytes (369 MiB) | 1 GiB |

O profile soma 1 GiB aos limites do conjunto padrão, cerca de 0,4 GiB em uso. A memória não é o motivo do no-go. Na soma dos limites contra 16 GiB: núcleo + `uc` soma 13 GiB (15 GiB com o container de testes) e cabe num host de 16 GB; núcleo + `uc` + `sql` soma 16 GiB; núcleo + `uc` + `orchestration` soma cerca de 14,6 GiB (16,6 GiB com o container de testes); núcleo + `uc` + `bi` soma 17 GiB, mais que 16 GiB ([plano, seção 4.1](../roadmap/v2-plan.md)).

## Limites {#limits}

A lista completa, com os motivos, está em [Limitações conhecidas](../reference/known-limitations.md#unity-catalog). Em resumo:

- O Trino e o Superset não enxergam o Unity Catalog: `uc` não é um catálogo do Trino.
- Uma tabela gerenciada é uma tabela Delta gerenciada pelo catálogo (reader versão 3). Ela só é lida pelo catálogo, nunca por caminho, então não dá para registrá-la no Hive Metastore para o Trino.
- Apagar uma tabela gerenciada libera os arquivos cerca de três minutos depois, quando o worker de limpeza do servidor roda.
- As permissões do Unity Catalog não são aplicadas no armazenamento: o Spark mantém a própria chave S3, então quem tem a chave lê todos os objetos.
- A autorização não está configurada (veja acima).

## Verificar

O `just test` roda o `tests/test_16_unity_catalog.py` quando o `unity-catalog` está no ar e o pula caso contrário, então o núcleo sozinho continua verde. Para rodar só esse módulo: `just up uc`, depois `just test -k unity_catalog`. Os testes criam schemas chamados `fdsmoke_<run id>` no catálogo `uc` e os apagam depois ([Testes e CI](../development/testing.md)).
