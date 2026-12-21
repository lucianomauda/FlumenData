# Acesso remoto

Por padrão, toda porta publicada do FlumenData escuta em `127.0.0.1`, a própria máquina onde a stack roda. Esta página explica as quatro variáveis que controlam a exposição, o que é publicado onde e como alcançar uma stack que roda em outra máquina (um servidor Linux headless na rede local, ou um WSL2 visto de fora): pelo gateway autenticado com TLS (profile `gateway`) ou por um túnel SSH. A decisão por trás deste desenho é o [ADR-008](../adr/0008-remote-access.md).

## As quatro variáveis

Defina-as no `.env` (nunca no `versions.env`). O `just up` aplica a mudança recriando os serviços afetados.

| Variável | Padrão | O que controla |
|---|---|---|
| `BIND_ADDRESS` | `127.0.0.1` | O endereço em que os serviços com autenticação própria são publicados: o RustFS e o JupyterLab, o Superset quando o profile `bi` está no ar e o Airflow quando o profile `orchestration` está no ar (uma só variável publica todos juntos). HTTP puro: com o gateway ligado, deixe-a no loopback |
| `LOCAL_BIND_ADDRESS` | `127.0.0.1` | O endereço dos endpoints sem autenticação: a UI do Spark master, o Spark History Server, o Spark Connect e o Trino (profiles `sql` e `bi`). Deve permanecer no loopback |
| `GATEWAY_BIND_ADDRESS` | `127.0.0.1` | O endereço em que o gateway Caddy publica suas cinco portas TLS. Usada só pelo gateway. Defina o endereço do servidor na rede local para servir a stack inteira na rede ([O gateway](#gateway)) |
| `PUBLIC_HOST` | `localhost` | O nome de host que os usuários digitam no navegador. Ele compõe as origens CORS padrão do console do RustFS, é o nome que as verificações de Host do Superset e do Airflow aceitam além de `localhost` (qualquer outro nome recebe 400; um endereço IP sempre funciona), é o nome no certificado do gateway e compõe a URL pública do Airflow atrás do gateway. Use o nome DNS do servidor, ou o IP dele na rede local quando não há DNS, quando a stack rodar em outra máquina |

## O que é publicado onde

| Serviço | Porta (variável, padrão) | Publicado em | Autenticação |
|---|---|---|---|
| API S3 do RustFS | 9000 (`RUSTFS_API_PORT`) | `BIND_ADDRESS` | Chave de acesso e segredo S3 |
| Console do RustFS | 9001 (`RUSTFS_CONSOLE_PORT`) | `BIND_ADDRESS` | Usuário e senha (`RUSTFS_ROOT_USER`, `RUSTFS_ROOT_PASSWORD`) |
| JupyterLab | 8888 (`JUPYTER_PORT`) | `BIND_ADDRESS` | Senha (`JUPYTER_PASSWORD` no `.env`) |
| UI do Spark master | 8080 (`SPARK_MASTER_UI_PORT`) | `LOCAL_BIND_ADDRESS` | Nenhuma |
| Spark Connect | 15002 (`SPARK_CONNECT_PORT`) | `LOCAL_BIND_ADDRESS` | Nenhuma |
| Spark History Server | 18080 (`SPARK_HISTORY_PORT`) | `LOCAL_BIND_ADDRESS` | Nenhuma |
| Trino (profiles `sql`, `bi`) | 8082 (`TRINO_PORT`) | `LOCAL_BIND_ADDRESS` | Nenhuma |
| Superset (profile `bi`) | 8088 (`SUPERSET_PORT`) | `BIND_ADDRESS`; **nenhuma porta no modo gateway** | Usuário `admin` e senha (`SUPERSET_ADMIN_PASSWORD` no `.env`) |
| Airflow (profile `orchestration`) | 8085 (`AIRFLOW_PORT`) | `BIND_ADDRESS`; **nenhuma porta no modo gateway** | Usuário `admin` e senha (`AIRFLOW_ADMIN_PASSWORD` no `.env`) |
| Gateway (profile `gateway`) | 8443, 8444, 8445, 8446, 8447 (`GATEWAY_PORT`, `GATEWAY_TRINO_PORT`, `GATEWAY_S3_PORT`, `GATEWAY_CONSOLE_PORT`, `GATEWAY_JUPYTER_PORT`) | `GATEWAY_BIND_ADDRESS` | TLS em toda porta; o usuário do gateway, um token bearer ou o login do próprio serviço, conforme a rota ([O gateway](#gateway)) |

O Spark Connect não tem autenticação: quem o alcança executa código com a chave S3 da carga de trabalho. Esse código roda em executors, que alcançam o Hive Metastore sem autenticação (controle total do catálogo), recebem o segredo de RPC do Spark e têm acesso de saída à internet. As UIs do Spark também não têm login, e o Trino também não: quem o alcança lê todas as tabelas e grava nos catálogos graváveis. Por isso elas nunca escutam em `BIND_ADDRESS`; chegam à rede somente através do gateway Caddy, que autentica cada requisição.

O loopback protege contra outros computadores, não contra outros usuários: o `127.0.0.1` vale por host, não por usuário, então qualquer conta ou processo local da máquina alcança esses endpoints. Mantenha a stack em um host em que você confia em todos que podem fazer login.

O PostgreSQL (5432), o Hive Metastore (9083), o RPC do Spark master (7077), o servidor de submissão REST do master (6066, desligado), a UI do worker (8081), o RPC do driver e o block manager (7078, 7079) e a UI da aplicação (4040) nunca são publicados. O mesmo vale para o servidor experimental do Unity Catalog (8080, profile `uc`): ele não tem login, então nunca é publicado e o gateway nunca o roteia ([Unity Catalog](../services/unity-catalog.md)).

O `scripts/check-pins.sh` roda na CI e em `just init`, `just up`, `just config`, `just scale-on`, `just gateway-on`, `just gateway-off` e `just test`; um `docker compose up` simples não o executa, então rode-o você mesmo depois de qualquer mudança no `.env` se subir a stack assim. Ele se recusa a continuar quando qualquer uma destas condições ocorre:

- `LOCAL_BIND_ADDRESS` não é um endereço de loopback (`127.0.0.0/8` ou `::1`);
- um serviço que não está na lista de serviços com autenticação nativa (RustFS, JupyterLab, Superset, Airflow) publica uma porta em um endereço fora do loopback, um desses serviços publica em um endereço que não é loopback nem `BIND_ADDRESS`, ou qualquer serviço publica em todas as interfaces (`0.0.0.0` ou `::`), o que inclui `BIND_ADDRESS=0.0.0.0` e `GATEWAY_BIND_ADDRESS=0.0.0.0`: use um endereço específico;
- `GATEWAY_BIND_ADDRESS` é um endereço da rede local diferente de `BIND_ADDRESS` e um serviço que não seja o `caddy` publica nele (com os padrões de loopback, todos os serviços publicam ali, e isso é normal), ou o `caddy` publica em outro lugar ou em uma porta que não seja de 8443 a 8447;
- um serviço publica uma das portas nunca publicadas acima;
- um serviço que nunca pode ser publicado publica qualquer porta: os one-shots de inicialização, o PostgreSQL, o Hive Metastore, os workers do Spark, o runner do pipeline, o proxy do socket do Docker, os containers do laboratório de engines, os containers de teste (`tests`, `gateway-probe`) e o `unity-catalog` (`NEVER_SERVICES` no `scripts/check-pins.sh`);
- o profile `gateway` está ligado sem o arquivo do modo gateway no `COMPOSE_FILE`, ou o contrário;
- o Superset ou o Airflow confiam em cabeçalhos encaminhados fora do modo gateway, publicam uma porta dentro dele, ou confiam em um endereço que não é o fixo do gateway;
- `GATEWAY_PROXY_IP` está fora de `GATEWAY_SUBNET` ou dentro de `GATEWAY_IP_RANGE`, a rede `gateway` ou `edge` não é `internal`, ou o `caddy` não tem limite de CPU;
- `PUBLIC_HOST` não é um nome de host nem um endereço IP (letras, dígitos, `.`, `-`, `_`; um endereço IPv6 entre `[colchetes]`; sem espaço, porta, chaves (`{` `}`) ou `*`), `GATEWAY_USER` tem um caractere fora de `[A-Za-z0-9._-]`, ou `RUSTFS_CORS_ORIGINS` contém `*`. O Caddyfile lê `PUBLIC_HOST` e `GATEWAY_USER` como texto, então o container do gateway os confere de novo na partida;
- com o gateway ligado, `SPARK_CONNECT_GATEWAY_TOKEN` não tem pelo menos 32 letras e dígitos (um `*` agiria como curinga na comparação do cabeçalho do gateway), ou `GATEWAY_PASSWORD` tem menos de 24 caracteres. Os valores gerados servem. A mensagem cita o nome da variável e nunca imprime o valor;
- `DATA_DIR` resolve para `/`, um diretório de sistema, o seu diretório home, o repositório ou um diretório acima dele ([a lista](../configuration/environment.md#data-on-the-host)), ou a origem de um bind mount (ou o arquivo de uma entrada `configs` ou `secrets`) tem um caminho real, com os links simbólicos seguidos, fora do repositório e do `DATA_DIR`, ou não está escrita de forma simples (espaço em branco, aspas ou barra invertida nela, ou um valor em duas linhas);
- qualquer serviço é privilegiado, tem uma entrada de `security_opt` que não seja `no-new-privileges:true`, não tem `cap_drop: ALL`, acrescenta uma capability, compartilha um namespace do host ou de outro container (`pid`, `ipc`, `uts`, `userns_mode`, `cgroup`), tem `devices`, `gpus`, reservas de dispositivo ou `sysctls`, acrescenta o grupo root em `group_add`, ou tem um `user:` root (uid ou gid, em qualquer grafia), e toda imagem upstream precisa definir um `user:` explícito que não seja root. O PostgreSQL (que começa como root e acrescenta no máximo cinco capabilities) e o proxy do socket do Docker (root, para ler o socket) são as únicas exceções ([H15](../reference/compatibility.md#h15)). Por isso um `HOST_UID` ou `HOST_GID` root também é recusado: rode o `just init` como um usuário comum, ou siga [a recuperação](../configuration/environment.md#host-uid);
- o `COMPOSE_PROJECT_NAME` está definido com algo que não seja `flumendata`;
- o `unity-catalog` entra em uma rede que não seja a `cluster`.

Ele também imprime um aviso, sem falhar, quando o modo gateway está ligado e `BIND_ADDRESS` não é loopback: o JupyterLab e o RustFS seriam servidos em HTTP puro na rede local ao lado do gateway com TLS.

## O gateway {#gateway}

O gateway é um container Caddy (`caddy`, profile `gateway`) que é a única entrada pela rede: TLS em toda porta, um login em tudo, e as UIs web e o Spark Connect atrás dele. Ele serve só HTTPS (sem porta 80, sem redirecionamento, sem HTTP/3). São cinco portas no host, todas publicadas em `GATEWAY_BIND_ADDRESS`:

| Porta (padrão) | Variável | O que há atrás dela |
|---|---|---|
| 8443 | `GATEWAY_PORT` | As UIs por caminho (`/spark/`, `/history/`, `/superset/`, `/airflow/`), uma página inicial em `/` e o Spark Connect (gRPC) |
| 8444 | `GATEWAY_TRINO_PORT` | O Trino: a UI web e o protocolo de cliente |
| 8445 | `GATEWAY_S3_PORT` | A API S3 do RustFS |
| 8446 | `GATEWAY_CONSOLE_PORT` | O console do RustFS |
| 8447 | `GATEWAY_JUPYTER_PORT` | O JupyterLab, servido em `/` |

O roteamento é por caminho sempre que uma aplicação consegue viver sob um e dividir a origem do navegador com as vizinhas é aceitável. Quatro serviços têm porta própria:

- **Trino.** O protocolo de cliente dele (CLI, JDBC, Python) não tem prefixo de caminho, e a UI web é feita para a raiz de um host (as páginas apontam para `/ui/assets/...`), então nenhum dos dois cabe em `/trino/`.
- **A API S3.** Uma requisição S3 é assinada (SigV4) junto com o host e o caminho, então não dá para acrescentar nem remover um prefixo no meio do caminho.
- **O console do RustFS.** Esta é uma escolha de separação de origem, não um limite do protocolo. É o console de administração do armazenamento, então ele mantém uma origem de navegador própria: um script de outra UI não consegue chamá-lo com a sua sessão. A API de administração dele é de mesma origem (a página chama `<origem>/rustfs/admin/v3`), um login assinado pela porta 8446 funciona e uma senha errada é recusada (os testes verificam as duas coisas).
- **O JupyterLab.** Ele executa código arbitrário e renderiza a saída dos notebooks, então tem origem própria: sob um caminho da porta 8443, um script de um notebook poderia comandar o Superset ou o Airflow com a sua sessão neles.

| Rota | Login |
|---|---|
| `/spark/` (UI do Spark master), `/history/` (History Server), Trino na 8444 | O usuário do gateway: `GATEWAY_USER` (padrão `flumen`) e `GATEWAY_PASSWORD` do `.env`, como autenticação HTTP basic |
| Spark Connect na 8443 | O token bearer `SPARK_CONNECT_GATEWAY_TOKEN` do `.env`; nada mais é aceito |
| `/superset/`, `/airflow/`, JupyterLab na 8447, S3 na 8445 e console na 8446 | O login do próprio serviço: nenhum segundo login na frente dele |

O `just init` gera `GATEWAY_PASSWORD` e `SPARK_CONNECT_GATEWAY_TOKEN` (aleatórios, no `.env`, nunca no repositório). Para ler um sem imprimir o arquivo inteiro: `sed -n 's/^GATEWAY_PASSWORD=//p' .env`.

### Ligando o gateway {#gateway-on}

No servidor:

```bash
just init
# edite o .env: veja as duas linhas abaixo
just gateway-on
just up bi orchestration
just gateway-ca
just urls
```

1. O `just init` acrescenta os dois segredos do gateway a um `.env` existente e cria `$DATA_DIR/gateway` (modo 700), onde o gateway guarda a sua autoridade certificadora.
2. No `.env`, para um servidor na rede local (mantenha `BIND_ADDRESS` e `LOCAL_BIND_ADDRESS` no loopback):

    ```bash
    GATEWAY_BIND_ADDRESS=192.168.1.20
    PUBLIC_HOST=server.example.lan
    ```

    `GATEWAY_BIND_ADDRESS` é o endereço em que as portas escutam. `PUBLIC_HOST` é o nome que as pessoas digitam, e a regra é que **os clientes digitam o `PUBLIC_HOST`**: o certificado é emitido para ele, e o `base_url` do Airflow é montado a partir dele. Só o fluxo de login foi testado por `localhost` com um `PUBLIC_HOST` diferente. Sem um nome DNS, defina `PUBLIC_HOST` como o endereço do servidor na rede local (`PUBLIC_HOST=192.168.1.20`): o navegador não envia nome de servidor quando recebe um endereço IP, e o gateway então serve o certificado do `PUBLIC_HOST`, que é validado contra esse endereço. Quando vários computadores usam o gateway, dê ao `PUBLIC_HOST` um nome que todos resolvam (uma linha no arquivo hosts de cada cliente resolve quando não há DNS). O gateway não reescreve o cabeçalho `Host`, então o Superset e o Airflow veem o nome que o navegador usou e aceitam só `localhost`, um endereço IP ou o `PUBLIC_HOST`. O certificado nomeia `localhost` (o próprio servidor), o `PUBLIC_HOST` e `gateway` (o nome que a sonda de testes usa). O `127.0.0.1` não é um nome do certificado: no servidor, digite `localhost`. Com os padrões, `https://localhost:8443/` funciona.
3. O `just gateway-on` escreve duas linhas no `.env`: `gateway` no `COMPOSE_PROFILES` e `COMPOSE_FILE=compose.yaml:compose/gateway-mode.yaml`. O segundo arquivo é o modo gateway: o Superset e o Airflow deixam de publicar qualquer porta, até no loopback, e confiam no endereço de cliente encaminhado só quando ele vem do gateway. Ele não inicia nada e pode ser repetido.
4. O `just up bi orchestration` sobe a stack (cite os profiles que você usa; o `just up` soma os profiles do `COMPOSE_PROFILES`, então o `gateway` entra). O `just up gateway` é recusado quando o modo não está ligado. Cuide da memória em um host de 16 GB: veja [O que saber](#gateway-limits).
5. O `just gateway-ca` exporta o certificado raiz para `$DATA_DIR/gateway/flumendata-root.crt` (`./data/gateway/flumendata-root.crt` por padrão) e imprime assunto, validade e a impressão digital SHA-256. Ele falha até o gateway ter iniciado uma vez.
6. O `just urls` imprime os endereços do modo atual.

Para voltar: o `just gateway-off` tira o `gateway` do `COMPOSE_PROFILES` (os outros profiles ficam) e apaga a linha `COMPOSE_FILE` do `.env`, e remove o container `caddy`, então nada continua escutando em `GATEWAY_BIND_ADDRESS`. O `just up` recria então o Superset e o Airflow com as portas deles. A autoridade certificadora fica em `$DATA_DIR/gateway`, então religar o gateway mantém a mesma raiz. (O `just down` também remove o container, e a autoridade permanece.)

No modo gateway, as aplicações que vivem sob um caminho são servidas sob ele até no próprio host: o Superset em `https://localhost:8443/superset/` e o Airflow em `https://localhost:8443/airflow/`. O JupyterLab fica em `https://localhost:8447/` (a porta direta dele, `http://localhost:8888/`, continua funcionando em `BIND_ADDRESS`). O antigo caminho `/jupyter/` da porta 8443 responde 404.

### Os endereços

Com os padrões, o `just urls` imprime (os profiles que você roda decidem quais respondem):

| Endereço | O quê |
|---|---|
| `https://<PUBLIC_HOST>:8443/` | A página inicial com estes links |
| `https://<PUBLIC_HOST>:8443/spark/` | UI do Spark master (usuário do gateway) |
| `https://<PUBLIC_HOST>:8443/history/` | Spark History Server (usuário do gateway) |
| `https://<PUBLIC_HOST>:8447/` | JupyterLab (`JUPYTER_PASSWORD`) |
| `https://<PUBLIC_HOST>:8443/superset/` | Superset, profile `bi` (`admin`) |
| `https://<PUBLIC_HOST>:8443/airflow/` | Airflow, profile `orchestration` (`admin`) |
| `https://<PUBLIC_HOST>:8444/` | Trino, profiles `sql` ou `bi` (usuário do gateway) |
| `https://<PUBLIC_HOST>:8445/` | A API S3 |
| `https://<PUBLIC_HOST>:8446/rustfs/console/index.html` | O console do RustFS |
| `sc://<PUBLIC_HOST>:8443/;use_ssl=true;token=<SPARK_CONNECT_GATEWAY_TOKEN>` | Spark Connect |

A raiz da porta do console responde 403 (também na porta própria 9001): o console começa em `/rustfs/console/index.html`. A Execution API de tarefas do Airflow (`/airflow/execution/`) é para as tarefas que rodam dentro do container do Airflow e responde 404 pelo gateway.

### Confiando no certificado raiz {#gateway-ca}

Os certificados do gateway são assinados pela autoridade certificadora dele, então cada cliente passa a confiar na raiz uma vez. Copie o `flumendata-root.crt` (o certificado público; a chave privada nunca sai do servidor) para o cliente, por exemplo com `scp user@server:<repositório>/data/gateway/flumendata-root.crt .` (o caminho que o `just gateway-ca` imprimiu), e **compare a impressão digital SHA-256 dele com a que o `just gateway-ca` imprimiu no servidor antes de confiar nele**:

```bash
openssl x509 -in flumendata-root.crt -noout -fingerprint -sha256
```

No Windows sem OpenSSL, `certutil -dump flumendata-root.crt` imprime o mesmo valor como `Cert Hash(sha256)`. Um certificado raiz em que você confia pode atestar qualquer site naquele computador, então instale-o só em computadores que você controla, e remova-o quando deixar de usar a stack.

O mesmo vale para a chave privada dessa raiz, `$DATA_DIR/gateway/caddy/pki/authorities/local/root.key` no servidor (só o dono lê, modo 600): quem a tiver pode assinar um certificado para qualquer site, e todo cliente que confia na raiz vai aceitá-lo. Mantenha `$DATA_DIR/gateway` fora de backups e cópias sem criptografia. Depois de `just clean --data`, ou depois de perder ou vazar a chave, o gateway cria uma raiz nova no próximo início: exporte-a de novo com `just gateway-ca`, instale-a e **remova a raiz antiga de todos os clientes**.

#### Windows {#trust-windows}

Execute `certmgr.msc` (este usuário) ou `certlm.msc` (todos os usuários, como administrador), abra Autoridades de Certificação Raiz Confiáveis, depois Certificados, escolha Ação, Todas as Tarefas, Importar e selecione o arquivo. Pelo terminal, para o usuário atual: `certutil -user -addstore Root flumendata-root.crt` (o Windows pede a confirmação). O Edge e o Chrome usam esse repositório.

#### macOS {#trust-macos}

Abra o arquivo (o Acesso às Chaves abre), adicione-o ao chaveiro `Sistema`, abra-o, expanda Confiança e defina "Ao usar este certificado" como Sempre Confiar. Pelo terminal:

```bash
sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain flumendata-root.crt
```

O Safari e o Chrome usam o chaveiro.

#### Linux {#trust-linux}

Debian e Ubuntu:

```bash
sudo cp flumendata-root.crt /usr/local/share/ca-certificates/flumendata-root.crt
sudo update-ca-certificates
```

Fedora, RHEL e derivadas:

```bash
sudo cp flumendata-root.crt /etc/pki/ca-trust/source/anchors/flumendata-root.crt
sudo update-ca-trust
```

Isso cobre o `curl`, o `wget` e a maioria das ferramentas de linha de comando. O Chrome e o Chromium no Linux leem um banco por usuário: `certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n flumendata -i flumendata-root.crt` (o `certutil` do pacote `libnss3-tools`).

#### Firefox (qualquer sistema) {#trust-firefox}

O Firefox tem o próprio repositório. Abra Configurações, Privacidade e Segurança, Certificados, Ver Certificados, Autoridades, Importar, selecione o arquivo e marque "Confiar nesta CA para identificar sites". No Windows e no macOS, você pode em vez disso definir `security.enterprise_roots.enabled` como `true` em `about:config`, e o Firefox passa a usar o repositório do sistema.

### Clientes

Use o `PUBLIC_HOST` (ou `localhost` no próprio servidor) em todos os endereços abaixo. `$ROOT` é o caminho do `flumendata-root.crt` no cliente.

As variáveis de ambiente abaixo que apontam para um arquivo de certificados (`GRPC_DEFAULT_SSL_ROOTS_FILE_PATH`, `REQUESTS_CA_BUNDLE`, `SSL_CERT_FILE`, `AWS_CA_BUNDLE`) **substituem** o conjunto de confiança padrão do programa; elas não se somam a ele. Defina-as na frente do único comando que fala com o gateway, como nos exemplos, e não use `export` em um shell de uso geral: com só a raiz do FlumenData como conjunto, o HTTPS para o PyPI, a AWS e qualquer outro site falha. Se precisar dos dois, aponte a variável para um arquivo que tenha as CAs do sistema mais a raiz.

#### Spark Connect com Python

O cliente precisa casar com o servidor: `pyspark-client` igual a `SPARK_VERSION`, instalado a partir do lockfile descrito no [Início rápido](quickstart.md). O gRPC não lê o repositório do sistema operacional, então aponte-o para o certificado raiz e envie o token sobre TLS:

```bash
export SPARK_CONNECT_GATEWAY_TOKEN=...   # o valor no .env do servidor
GRPC_DEFAULT_SSL_ROOTS_FILE_PATH=$ROOT python connect.py
```

```python
import os
from pyspark.sql import SparkSession

url = f"sc://server.example.lan:8443/;use_ssl=true;token={os.environ['SPARK_CONNECT_GATEWAY_TOKEN']}"
spark = SparkSession.builder.remote(url).getOrCreate()
spark.range(5).show()
```

O `use_ssl=true` é obrigatório: o `pyspark-client` só envia o token sobre TLS, ou para o host chamado exatamente `localhost`, e é também por isso que o token é verificado no gateway e não pelo servidor Spark ([ADR-008](../adr/0008-remote-access.md)). Sem o token, ou com um errado, o gateway responde `UNAUTHENTICATED`. O gateway não corta uma consulta longa. No próprio servidor, `sc://localhost:15002` continua funcionando sem token e sem TLS, e os containers na rede Docker mantêm `sc://spark-connect:15002`.

#### Clientes HTTP em Python, boto3 e a AWS CLI

```bash
REQUESTS_CA_BUNDLE=$ROOT python your_script.py   # requests
SSL_CERT_FILE=$ROOT python your_script.py        # Python's ssl module and urllib
AWS_CA_BUNDLE=$ROOT aws --endpoint-url https://server.example.lan:8445 s3 ls   # the AWS CLI (boto3 reads the same variable)
```

Ou passe o caminho onde a biblioteca o aceita (`verify=` no `requests` e no `boto3`). Com a API S3 na porta 8445 e a chave da carga de trabalho do `.env` (`S3_ACCESS_KEY`, `S3_SECRET_KEY`; ela alcança só os buckets de `S3_BUCKETS`):

```python
import boto3
from botocore.config import Config

s3 = boto3.client(
    "s3",
    endpoint_url="https://server.example.lan:8445",
    aws_access_key_id="...",
    aws_secret_access_key="...",
    region_name="us-east-1",
    config=Config(s3={"addressing_style": "path"}),
    verify="/path/to/flumendata-root.crt",
)
print(s3.list_objects_v2(Bucket="lakehouse", MaxKeys=5).get("KeyCount"))
```

O mesmo endpoint atende qualquer cliente S3 (a AWS CLI com `--endpoint-url https://server.example.lan:8445`, o `rclone`, os drivers S3 do DBeaver e assim por diante): endereçamento path-style, região `us-east-1` e o certificado raiz como bundle de CA daquele cliente.

#### Java e JDBC: um truststore

O Java não lê o repositório do sistema operacional. Faça um truststore a partir do certificado raiz uma vez:

```bash
keytool -importcert -alias flumendata -file flumendata-root.crt -keystore flumendata-truststore.p12 -storetype PKCS12 -storepass changeit -noprompt
```

`changeit` é só a senha do arquivo (o arquivo guarda um certificado público). Depois passe-o à ferramenta Java, como opções da JVM (`-Djavax.net.ssl.trustStore=/path/flumendata-truststore.p12 -Djavax.net.ssl.trustStorePassword=changeit`) ou como propriedades do driver, como abaixo.

#### Trino: CLI, JDBC e DBeaver

O Trino aceita senhas só sobre TLS, e é por isso que o gateway existe para ele. Toda consulta roda como o usuário do gateway (`GATEWAY_USER`): o gateway define o usuário do Trino por conta própria e um cliente não consegue escolher outro, então as regras de `conf/trino/rules.json` valem para esse usuário.

```bash
trino --server https://server.example.lan:8444 --user flumen --password \
  --truststore-path flumendata-truststore.p12 --truststore-password changeit --truststore-type PKCS12 \
  --catalog delta
```

A CLI pede a senha (`GATEWAY_PASSWORD`). A URL JDBC é:

```text
jdbc:trino://server.example.lan:8444/delta?SSL=true&SSLTrustStorePath=/path/flumendata-truststore.p12&SSLTrustStorePassword=changeit&SSLTrustStoreType=PKCS12
```

com o usuário `flumen` e a senha do gateway como usuário e senha da conexão. No DBeaver, adicione uma conexão Trino com esse host, a porta 8444 e as credenciais, e defina as mesmas quatro propriedades `SSL...` em Driver properties (o DBeaver roda o próprio Java, então o repositório do sistema não ajuda). Em Python, `trino.dbapi.connect(host=..., port=8444, http_scheme="https", verify=<raiz>, auth=trino.auth.BasicAuthentication(user, password))`.

#### O console do RustFS e as outras páginas

Abra `https://server.example.lan:8446/rustfs/console/index.html` e entre com `RUSTFS_ROOT_USER` e `RUSTFS_ROOT_PASSWORD`. O console só aceita requisições do navegador vindas das origens da configuração CORS dele. No modo gateway, enquanto `RUSTFS_CORS_ORIGINS` não está definida, elas são `http://<PUBLIC_HOST>:<RUSTFS_CONSOLE_PORT>` e `https://<PUBLIC_HOST>:<GATEWAY_CONSOLE_PORT>`. Se você definir `RUSTFS_CORS_ORIGINS` por conta própria, inclua também a origem do gateway (`https://server.example.lan:8446`), ou o login na porta 8446 deixa de funcionar. Os testes entram pela porta 8446 com uma requisição assinada em SigV4, a mesma chamada que o console faz depois do formulário de login.

Em `/spark/` e `/history/` o navegador pede o usuário do gateway. O Superset, o Airflow e o JupyterLab mostram o próprio login (`admin` com `SUPERSET_ADMIN_PASSWORD` ou `AIRFLOW_ADMIN_PASSWORD`; o JupyterLab com `JUPYTER_PASSWORD`).

### Seu próprio certificado {#gateway-own-cert}

Para usar um certificado em que seus clientes já confiam (uma CA da empresa, por exemplo), coloque a cadeia completa em `$DATA_DIR/gateway/own-tls/cert.pem` e a chave em `$DATA_DIR/gateway/own-tls/key.pem`, defina `GATEWAY_OWN_CERT=1` no `.env` e rode `just up`. O gateway se recusa a iniciar quando falta qualquer um dos arquivos. O certificado precisa nomear o `PUBLIC_HOST`. Os clientes então não precisam instalar raiz alguma, e o `just gateway-ca` não se aplica.

- **Guarde uma cópia dos dois arquivos fora do `DATA_DIR`.** O `$DATA_DIR/gateway` é apagado pelo `just clean --data`, junto com a autoridade certificadora.
- **O `just test` neste modo não foi testado.** A sonda de testes alcança o gateway pelos nomes `gateway` e `localhost` e lê a CA que assinou o seu certificado em `$DATA_DIR/gateway/own-tls/ca.pem`, então o certificado também precisa nomear `gateway` e `localhost` para o `just test` passar. O modo de certificado próprio foi validado só pela verificação da configuração (`just lint gateway`), não por uma execução real.

### O que saber {#gateway-limits}

- **As senhas do gateway não têm bloqueio, e uma senha errada custa CPU.** A autenticação basic do usuário do gateway não tem limitação de tentativas (o Caddy não tem); ela se apoia na longa `GATEWAY_PASSWORD` aleatória. Cada senha errada enviada a `/spark/`, `/history/` ou ao Trino custa uma verificação bcrypt (custo 10, mais barato que o padrão 14 do Caddy, que uma senha aleatória de 192 bits não precisa). O container `caddy` é limitado a `GATEWAY_CPUS` CPUs (padrão 1), então uma enxurrada de senhas erradas vinda da rede local deixa lento o próprio gateway e mais nada: em uma medição com 600 senhas erradas, 60 por vez, o gateway ficou na sua cota e respondeu `/healthz` em cerca de 1,5 s em vez de 4 ms, e os outros containers continuaram ociosos. O Superset e o Airflow mantêm as próprias limitações de tentativas, que veem o endereço real do cliente.
- **O JupyterLab não tem limitação de tentativas de login.** Quem alcança a porta 8447 pode tentar senhas sem limite. Mantenha `JUPYTER_PASSWORD` aleatória (a gerada) ou uma frase longa: o `just jupyter-password` exige pelo menos 16 caracteres.
- **A rede Docker é tão confiável quanto antes.** Um container na rede Docker de clientes ainda alcança o Spark Connect, o Trino e o metastore diretamente, sem token e com qualquer nome de usuário do Trino. O gateway protege o que vem da rede, não o que roda ao lado da stack.
- **O Superset, o Airflow e as UIs do Spark dividem uma origem de navegador** (`https://<PUBLIC_HOST>:8443`). Um script que roda em um deles pode agir com a sua sessão nos outros: um XSS armazenado em uma página da UI do Spark, por exemplo, poderia chamar o Superset ou o Airflow como você. O JupyterLab (8447), o Trino (8444) e o console do RustFS (8446) têm origens próprias por esse motivo. Note que os navegadores guardam cookies por nome de host, não por porta, então o cookie do JupyterLab (`Path=/`) também é enviado às outras portas do mesmo host, e os cookies do Superset e do Airflow são enviados à porta 8447 (o gateway responde 404 ali para `/superset*` e `/airflow*`, então eles nunca chegam ao JupyterLab): o que mantém as origens separadas é a política de mesma origem do navegador e a verificação de `Origin` do próprio JupyterLab, não o conjunto de cookies. Não abra páginas não confiáveis na sessão do navegador em que você está autenticado.
- **Links da UI do Spark.** No modo gateway, `spark.ui.reverseProxyUrl=/spark` é definido no master, nos workers e no driver do Spark Connect, então os links das UIs (workers, aplicações, recursos estáticos) ficam sob `/spark/` para qualquer nome que você digitou. Eles são relativos a `/spark`, que só o gateway serve: a UI do master acessada diretamente (porta 8080 do loopback) ou por um túnel SSH aparece sem estilos e os links dela respondem 404. Use o endereço do gateway para as UIs do Spark neste modo. O History Server é servido em `/history/` e não usa essa configuração.
- **Vários serviços em um host de 16 GB.** O núcleo + `bi` + `orchestration` soma cerca de 17,6 GiB de limites com o gateway (limites são tetos; o plano recomenda `bi` ou `orchestration` em um host de 16 GB, não os dois). O container `caddy` é pequeno (limite de 128 MB). Em 16 GB, suba um dos profiles por vez.
- **A porta 443** é possível (`GATEWAY_PORT=443` muda só o lado do host), mas não foi testada; o padrão é a 8443.
- **Mudar `PUBLIC_HOST` ou as portas** recria o Caddy, o Airflow e o RustFS no próximo `just up`.
- **Conflito de sub-rede.** O gateway, o Superset e o Airflow dividem uma rede privada. Os padrões são `GATEWAY_SUBNET=172.30.254.0/24`, `GATEWAY_IP_RANGE=172.30.254.128/25` (os endereços que o Docker distribui ao Superset e ao Airflow) e `GATEWAY_PROXY_IP=172.30.254.2` (o endereço fixo do gateway, o único em que o Superset e o Airflow confiam). Se a sub-rede colidir com uma rede sua, defina as três juntas no `.env`: `GATEWAY_PROXY_IP` dentro da nova sub-rede e fora da nova faixa. O `check-pins.sh` recusa qualquer outra combinação.
- **O log de acesso e o endereço do cliente.** O Caddy registra o endereço da conexão TCP e o escreve em `X-Forwarded-For`; os cabeçalhos que um cliente poderia enviar para alegar outro endereço (`Forwarded`, `X-Real-Ip` e os demais) são removidos. Um cliente na rede Docker ainda pode alegar qualquer endereço quando fala com um serviço diretamente.
- **HTTP puro ao lado do gateway.** Se `BIND_ADDRESS` é um endereço da rede local enquanto o gateway está ligado, o JupyterLab e o RustFS continuam servidos em HTTP puro ali; o `just gateway-on` e o `just up` imprimem um aviso. Mantenha `BIND_ADDRESS` no loopback.
- **Achados da imagem do Caddy.** A varredura da imagem do Caddy tem achados de severidade alta, a maioria na biblioteca padrão do Go, e ainda não existe uma versão corrigida do Caddy. Eles estão aceitos até a data de expiração da tabela, cada um com a sua nota de alcance, sob a condição H14 dos [achados aceitos](../reference/compatibility.md#achados-do-trivy-aceitos-nas-imagens-construidas). O CI escaneia a imagem em toda execução, e a tarefa 5.4 verifica de novo se há uma versão corrigida antes do release.

## Um túnel SSH até o servidor {#ssh-tunnel}

Sem o gateway, ou como alternativa a ele, o caminho de outro computador é um túnel SSH: ele leva as portas que você pedir por uma conexão criptografada e a stack continua escutando no loopback. Não precisa de certificado nem do modo gateway; funciona com o Superset e o Airflow nas portas próprias deles (no modo gateway eles não têm porta, então use o gateway ali). Execute isto no seu computador, com as portas padrão:

```bash
ssh -N -L 127.0.0.1:15002:127.0.0.1:15002 -L 127.0.0.1:8080:127.0.0.1:8080 -L 127.0.0.1:18080:127.0.0.1:18080 -L 127.0.0.1:8888:127.0.0.1:8888 user@server
```

Enquanto ele roda, `sc://localhost:15002` alcança o Spark Connect (veja o [Início rápido](quickstart.md)), `http://localhost:8080` a UI do master (fora do modo gateway), `http://localhost:18080` o History Server e `http://localhost:8888` o JupyterLab (entre com `JUPYTER_PASSWORD`), como se a stack fosse local. O `-N` não abre shell; encerre o túnel com Ctrl+C. O `127.0.0.1:` do início faz o túnel escutar só no loopback do seu computador (sem ele, o SSH pode escutar em todas as interfaces do seu computador, e qualquer pessoa na sua rede poderia usar o túnel). Se você mudou uma variável de porta no `.env` do servidor, use esse valor depois do último dois-pontos; o número depois do primeiro `127.0.0.1:` é a porta no seu computador e pode ser qualquer uma livre. O JupyterLab fica em `http://localhost:8888/` também no modo gateway (a porta direta dele não muda).

Com o profile `sql` ou `bi` no ar, acrescente o Trino, e com `bi` o Superset (ele escuta em `BIND_ADDRESS`, loopback por padrão, então o mesmo tipo de túnel o alcança):

```bash
ssh -N -L 127.0.0.1:8082:127.0.0.1:8082 -L 127.0.0.1:8088:127.0.0.1:8088 user@server
```

`http://localhost:8088` é então o Superset (entre como `admin` com `SUPERSET_ADMIN_PASSWORD`; o nome `localhost` é um que a verificação de Host dele aceita) e `localhost:8082` é o Trino, para um cliente no seu computador.

Com o profile `orchestration` no ar, o Airflow também escuta em `BIND_ADDRESS`, então mais um encaminhamento o alcança:

```bash
ssh -N -L 127.0.0.1:8085:127.0.0.1:8085 user@server
```

`http://localhost:8085` é então o Airflow (entre como `admin` com `AIRFLOW_ADMIN_PASSWORD`; `localhost` é um nome que a verificação de Host dele aceita).

O console e a API S3 do RustFS escutam em `BIND_ADDRESS`, que também é loopback por padrão, então usam o mesmo tipo de túnel:

```bash
ssh -N -L 127.0.0.1:9001:127.0.0.1:9001 -L 127.0.0.1:9000:127.0.0.1:9000 user@server
```

Mantenha o console na porta 9001 do seu computador. O console só aceita requisições do navegador vindas da origem da configuração CORS dele, que por padrão é `http://<PUBLIC_HOST>:<RUSTFS_CONSOLE_PORT>`, ou seja, `http://localhost:9001` com os padrões. Se usar outra porta local, defina `RUSTFS_CORS_ORIGINS` no `.env` do servidor com a origem que você realmente digita, por exemplo `RUSTFS_CORS_ORIGINS=http://localhost:19001`, e rode `just up`. No modo gateway, um `RUSTFS_CORS_ORIGINS` explícito substitui a lista padrão, que inclui a origem do gateway: acrescente `https://<PUBLIC_HOST>:<GATEWAY_CONSOLE_PORT>` a ele (separado por vírgula), ou o console da porta 8446 deixa de funcionar.

## Publicando o RustFS, o JupyterLab, o Superset e o Airflow na rede local em HTTP puro {#lan}

O RustFS, o JupyterLab, o Superset e o Airflow têm autenticação própria, então o `BIND_ADDRESS` pode publicá-los na rede sem o gateway. Ele publica todos juntos (o Superset só quando o profile `bi` está no ar, o Airflow só quando o `orchestration` está); não há uma chave separada para um deles. Isto não funciona no modo gateway, em que o Superset e o Airflow não publicam porta: use [o gateway](#gateway) para eles. No servidor, defina no `.env` o endereço e o nome do próprio servidor na rede local:

```bash
BIND_ADDRESS=192.168.1.20
PUBLIC_HOST=storage.example.lan
```

Depois rode `just up`, ou `just up bi` se você usa o Superset e `just up orchestration` se usa o Airflow (um `just up` simples não mexe neles). O console fica em `http://storage.example.lan:9001`, porque a origem CORS dele acompanha o `PUBLIC_HOST`, o JupyterLab em `http://storage.example.lan:8888`, o Superset em `http://storage.example.lan:8088` e o Airflow em `http://storage.example.lan:8085` (as verificações de Host deles aceitam esse nome porque ele é o `PUBLIC_HOST`; por endereço IP também funcionam); para permitir vários nomes do console, liste-os (separados por vírgula) em `RUSTFS_CORS_ORIGINS`. **O tráfego é HTTP puro:** a senha root do RustFS, a senha do JupyterLab e as senhas do Superset e do Airflow atravessam a rede em claro a cada login (assim como os cookies de sessão do Superset e do Airflow, os tokens de API do Airflow e as consultas que você executa), o cookie de sessão do JupyterLab e tudo o que você digita em um notebook ou terminal podem ser lidos por qualquer um no caminho (um notebook executa qualquer código como o usuário do container), e todos os dados S3 ficam sem criptografia. O gateway (TLS em toda porta) ou o túnel SSH acima é o caminho recomendado, mesmo em uma rede local; publique-os assim só em uma rede em que você confia totalmente. Os endpoints do Spark continuam no loopback, não importa o que você defina aqui.

## Notas por tipo de host

### WSL2 {#wsl2}

- Do Windows, no mesmo PC, as portas são alcançáveis como `localhost`: o WSL2 encaminha por padrão as portas de loopback da distro para o Windows (`localhostForwarding` no `.wslconfig`). Nada mais é preciso para um navegador ou cliente nesse PC, inclusive para o gateway: `https://localhost:8443/`.
- Para o navegador e os clientes do Windows confiarem no gateway, importe o `flumendata-root.crt` no repositório do **Windows** (veja [Windows](#trust-windows) acima). O arquivo está no lado Linux; o Windows o alcança em `\\wsl.localhost\<distro>\home\<usuário>\FlumenData\data\gateway\flumendata-root.crt` (ou copie-o com `cp` para uma pasta do Windows, como `/mnt/c/Users/<usuário>/`). Uma distro WSL só confia nele quando você o instala também dentro da distro ([Linux](#trust-linux)).
- Outro computador na rede não alcança uma stack WSL2 no modo NAT padrão, e `GATEWAY_BIND_ADDRESS` ou `BIND_ADDRESS` seria um endereço dentro da rede virtual do WSL, não o do seu PC. Para acesso de outras máquinas, rode o FlumenData em um servidor Linux e use o gateway ou o túnel acima, ou leia o [guia de rede do WSL](https://learn.microsoft.com/windows/wsl/networking) da Microsoft sobre o modo mirrored e as regras de firewall do Windows de que ele precisa.
- Se `http://localhost:9001` ou `https://localhost:8443/` não abrir no Windows, confira se a stack está saudável (`just health`) e se o `localhostForwarding` não foi desligado no `.wslconfig`; depois rode `wsl --shutdown` e inicie a distro de novo.

### Linux bare-metal

Nada é específico deste tipo de host. Use `localhost` na própria máquina (com o gateway ligado, `https://localhost:8443/` depois de confiar na raiz naquela máquina), ou o procedimento de servidor acima quando você a alcança de outro computador.

### Servidor headless na rede local

A configuração recomendada é o gateway: `GATEWAY_BIND_ADDRESS` com o endereço do servidor na rede local, `BIND_ADDRESS` e `LOCAL_BIND_ADDRESS` no loopback, e o certificado raiz instalado em cada cliente. Ou mantenha tudo no loopback e use os túneis SSH acima. Os comandos da stack rodam em uma sessão SSH no servidor (veja [Instalação](installation.md)). Quando você alcança o servidor de vários computadores, dê ao `PUBLIC_HOST` um nome que todos resolvam, ou o endereço do servidor na rede local quando não há DNS.

## Próximos passos {#next-steps}

- [Arquitetura](architecture.md): as redes e o que cada serviço expõe.
- [RustFS](../services/rustfs.md): portas, credenciais e a configuração de CORS.
- [Variáveis de Ambiente](../configuration/environment.md): todas as variáveis do `.env`, inclusive as do gateway.
