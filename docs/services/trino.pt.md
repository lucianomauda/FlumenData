# Trino

O Trino é o motor SQL sobre o lakehouse. Ele lê as tabelas Delta que o Spark cria, pelo mesmo Hive Metastore e pelo mesmo armazenamento RustFS, então uma tabela feita em um notebook pode ser consultada de um cliente SQL sem nenhuma cópia. O Superset ([Superset](superset.md)) lê o lakehouse por ele. A imagem é a imagem oficial do Trino, fixada no `versions.env` como `TRINO_IMAGE` (versão 484, veja a [página de compatibilidade](../reference/compatibility.md)); tudo o que é específico do FlumenData é configuração em `conf/trino/`.

## Iniciando {#starting}

```bash
just up sql
```

O profile `sql` adiciona o Trino ao núcleo. O `just up bi` também o inicia, porque o Superset depende dele, então você nunca precisa nomear os dois profiles. O Trino sobe depois que o Hive Metastore e o one-shot de armazenamento estão prontos e pode levar um minuto ou mais para responder depois de criado.

| Aspecto | Valor |
|---|---|
| Porta | 8082 (`TRINO_PORT`), HTTP |
| Publicado em | `LOCAL_BIND_ADDRESS` (`127.0.0.1`), nunca em `BIND_ADDRESS` |
| Autenticação | Nenhuma: qualquer nome de usuário é aceito |
| Redes | A rede de clientes (para o JupyterLab, os testes e o Superset) e a rede do motor (para alcançar o metastore) |
| Acesso ao armazenamento | A chave S3 de workload, nunca a conta root do RustFS |
| Memória | Limite de 3 GiB; o heap da JVM é fixo em 1536 MiB e uma consulta pode usar 640 MB |
| Healthcheck | O próprio teste da imagem: o servidor terminou de carregar seus catálogos e aceita consultas |

Para uma olhada rápida, abra o cliente de linha de comando do Trino no container:

```bash
just trino
just trino --execute "SHOW CATALOGS"
just trino --catalog delta --execute "SHOW SCHEMAS"
```

Os argumentos vão para a CLI do Trino ([Comandos](../configuration/commands.md#trino)). O `just trino` exige que `sql` ou `bi` esteja rodando. A verificação de que o próprio Trino funciona, sem tocar no armazenamento nem no catálogo, é `just trino --catalog tpch --schema tiny --execute "SELECT count(*) FROM orders"` (15000 linhas).

## Catálogos {#catalogs}

Um catálogo do Trino é uma conexão nomeada com uma fonte de dados. Um database do Spark é um schema do Trino, então a tabela `demo.people` do [início rápido](../getting-started/quickstart.md) é `delta.demo.people` aqui.

| Catálogo | O que é | Quem pode usar |
|---|---|---|
| `delta` | As tabelas Delta do lakehouse, as que o Spark cria | Qualquer usuário, para ler e escrever (veja [Escrita](#writing)); **não** o usuário `superset` |
| `hive` | Tabelas no estilo Hive do mesmo metastore (Parquet, ORC, CSV). Uma tabela Delta encontrada por ele é atendida pelo `delta`, então `hive.demo.people` e `delta.demo.people` funcionam | Qualquer usuário, para ler e escrever o que o próprio Trino gerencia; **não** o usuário `superset` |
| `delta_ro` | As mesmas tabelas do `delta`, somente leitura: o conector recusa toda escrita e todo procedimento de tabela, como `OPTIMIZE` | Qualquer usuário. É o único catálogo Delta que o usuário `superset` pode usar |
| `hive_ro` | As mesmas tabelas do `hive`, somente leitura | Qualquer usuário. O usuário `superset` pode usá-lo |
| `tpch` | Dados gerados na hora (schemas `tiny`, `sf1`, `sf100`, ...), sem armazenamento por trás | Qualquer usuário, para ler |

O catálogo `system` do próprio Trino (nós, consultas, metadados) também existe; o usuário `superset` pode lê-lo, e é isso que permite ao botão "Stop" do SQL Lab encerrar uma consulta. As regras estão em `conf/trino/rules.json` e `conf/trino/access-control.properties`, que explicam cada linha. O Trino lê esses arquivos quando inicia: depois de uma edição, rode `docker compose --profile sql restart trino`.

O nome de usuário é o que o cliente enviar, e o Trino não o verifica. A regra que mantém o `superset` fora dos catálogos graváveis é, portanto, uma proteção contra enganos e contra outras pessoas que usem o Superset, não uma fronteira de segurança: quem alcançar a porta 8082 (ou a rede Docker) pode enviar outro nome. Pelo gateway a identidade não é escolha do cliente: veja [o gateway](#gateway).

## Conectando um cliente SQL {#client}

Qualquer cliente com o driver do Trino serve (DBeaver, a CLI do Trino, um cliente JDBC ou Python). Use:

| Configuração | Valor |
|---|---|
| Host e porta | `localhost` e 8082 |
| Usuário | Qualquer nome que quiser (ele aparece na lista de consultas do Trino) |
| Senha | Nenhuma; deixe vazia |
| TLS | Desligado (HTTP puro) |
| URL JDBC | `jdbc:trino://localhost:8082/delta` |

Em Python, na sua própria máquina, com o pacote `trino`:

```python
import trino

connection = trino.dbapi.connect(host="localhost", port=8082, user="me", catalog="delta", schema="demo")
cursor = connection.cursor()
cursor.execute("SELECT * FROM people")
print(cursor.fetchall())
```

A imagem do JupyterLab não tem cliente do Trino; use Spark SQL nos notebooks. De outra máquina, use o gateway ([abaixo](#gateway)) ou abra antes um túnel SSH ([Acesso remoto](../getting-started/remote-access.md#ssh-tunnel)); o `localhost:8082` do seu computador passa a ser o Trino do servidor, no WSL2, no Linux bare-metal e em um servidor headless.

## Por que não tem senha {#no-password}

O Trino só aceita senhas sobre TLS, e o próprio Trino serve HTTP puro. A porta dele, portanto, é publicada só em `LOCAL_BIND_ADDRESS`, que o `scripts/check-pins.sh` obriga a ficar no loopback, e ela nunca chega diretamente à rede local. As ferramentas SQL rodam na mesma máquina da stack, por um túnel ou pelo gateway.

## Pelo gateway {#gateway}

Com o profile `gateway` ligado ([Acesso remoto](../getting-started/remote-access.md#gateway)), o Trino fica em `https://<PUBLIC_HOST>:8444/` (porta própria do gateway, porque o protocolo de cliente e a UI web dele não cabem sob um caminho): a CLI, o JDBC (`jdbc:trino://<PUBLIC_HOST>:8444/delta?SSL=true&...`), o DBeaver e a UI web entram com o usuário do gateway (`GATEWAY_USER`, `GATEWAY_PASSWORD`) por TLS, depois que o cliente confia no certificado raiz do gateway. O gateway define o usuário do Trino por conta própria, como o usuário do gateway, e descarta os cabeçalhos que poderiam nomear outro usuário ou passar credenciais, então o cliente não escolhe a identidade ali e as regras de acesso do `conf/trino/rules.json` valem para o usuário do gateway. O `http-server.process-forwarded=true` em `conf/trino/config.properties` faz os links das respostas de uma consulta apontarem de volta para o gateway. Um container da rede Docker continua alcançando `trino:8080` com qualquer nome de usuário, como antes.

!!! warning "Pare o Trino quando não estiver usando"
    O Trino executa qualquer SQL que receber, inclusive `DROP` e `DELETE` em todas as tabelas do lakehouse, e não verifica o cabeçalho `Host`. Uma página web no seu navegador poderia, em tese, alcançar `localhost:8082` por DNS rebinding e enviar consultas (no WSL2 o navegador do Windows também alcança portas presas ao loopback da distro). Isso não foi testado aqui. O conselho é rodar o `sql` só enquanto você o usa, e manter o túnel e o endereço de bind padrão para uso pela rede local. Para parar só o Trino: `docker compose --profile sql stop trino` (o Superset depende dele: com o `bi` rodando, pare os dois com `docker compose --profile bi stop superset trino`, ou o `just down` para tudo). O Superset tem a própria verificação de Host; o Trino não.

## Escrita {#writing}

O Spark Connect é o escritor principal das tabelas Delta compartilhadas, e o Trino pode escrever numa tabela que o Spark também escreve: a combinação foi testada e nenhum commit foi perdido. O que esperar, sobretudo que `UPDATE`, `DELETE` e `MERGE` podem falhar com um erro de conflito e devem ser executados de novo, está em um só lugar: [Apache Spark, duas regras a seguir](spark.md#two-rules). O Trino cria e preenche tabelas em `delta` e `hive` normalmente; o Trino se recusa a escrever em uma tabela com row tracking. Os smoke tests criam uma tabela no Spark e a leem no Trino, depois criam uma no Trino e a leem no Spark.

O Trino confirma commits no S3 com escritas condicionais. O `conf/trino/catalog/delta.properties` define `delta.s3.transaction-log-conditional-writes.enabled=true` explicitamente: nunca a desligue. `delta.enable-non-concurrent-writes` fica no padrão (false), então sem as escritas condicionais o Trino se recusa a escrever em vez de arriscar perder um commit.

## Memória e limites {#memory}

O container tem limite de 3 GiB. O heap da JVM é fixo em 1536 MiB, uma consulta pode usar 640 MB dele por nó, e 512 MB do heap ficam livres para o que o Trino não contabiliza. Não há spill em disco (o sistema de arquivos raiz é somente leitura), então uma consulta que precisa de mais memória falha com um erro claro em vez de encher um disco. Medido: cerca de 1,3 a 2 GiB em repouso e cerca de 2,2 GiB durante os smoke tests completos, e o pico do kernel depois de uma suíte chegou a 2,4 GiB. A tabela está no [orçamento de memória](../getting-started/host-setup.md#memory-and-profiles). As configurações estão em `conf/trino/config.properties` e `conf/trino/jvm.config`, com a aritmética em `compose/sql.yaml`.

Os catálogos são estáticos: para adicionar ou mudar um, edite os arquivos de `conf/trino/catalog/` e reinicie o Trino. `CREATE CATALOG` não está disponível.

## Problemas e soluções {#problems}

| Sintoma | Causa | O que fazer |
|---|---|---|
| O `just trino` diz que o serviço não está rodando | `sql` e `bi` estão desligados | `just up sql` |
| O cliente recebe "server is still initializing" por um tempo depois do `just up` | O Trino carrega seus catálogos ao iniciar | Espere; o `just up` espera o healthcheck |
| `Query exceeded per-node memory limit` | A consulta precisa de mais de 640 MB neste nó único | Filtre ou agregue antes, ou use o Spark |
| Uma tabela que o Spark acabou de criar não aparece | Catálogo ou schema errado | `SHOW SCHEMAS FROM delta` e depois `SHOW TABLES FROM delta.<schema>` |
| Um cliente em outra máquina não consegue conectar | O Trino está no loopback do servidor | Use um túnel SSH |
