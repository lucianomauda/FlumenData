# Acesso remoto

Por padrão, toda porta publicada do FlumenData escuta em `127.0.0.1`, a própria máquina onde a stack roda. Esta página explica as três variáveis que controlam a exposição, o que é publicado onde e como alcançar uma stack que roda em outra máquina (um servidor Linux headless na rede local, ou um WSL2 visto de fora) antes de o gateway autenticado chegar, na fase 5. A decisão por trás deste desenho é o [ADR-008](../adr/0008-remote-access.md).

## As três variáveis

Defina-as no `.env` (nunca no `versions.env`). O `just up` aplica a mudança recriando os serviços afetados.

| Variável | Padrão | O que controla |
|---|---|---|
| `BIND_ADDRESS` | `127.0.0.1` | O endereço em que os serviços com autenticação própria são publicados: o RustFS e o JupyterLab, o Superset quando o profile `bi` está no ar e o Airflow quando o profile `orchestration` está no ar (uma só variável publica todos juntos); numa fase futura, o gateway. Defina o endereço do servidor na rede local para servi-los na rede |
| `LOCAL_BIND_ADDRESS` | `127.0.0.1` | O endereço dos endpoints sem autenticação: a UI do Spark master, o Spark History Server, o Spark Connect e o Trino (profiles `sql` e `bi`). Deve permanecer no loopback |
| `PUBLIC_HOST` | `localhost` | O nome de host que os usuários digitam no navegador. Ele compõe a origem CORS padrão do console do RustFS, é o nome que as verificações de Host do Superset e do Airflow aceitam além de `localhost` (qualquer outro nome recebe 400; um endereço IP sempre funciona) e, nas próximas fases, redirecionamentos. Use o nome DNS ou o IP do servidor quando a stack rodar em outra máquina |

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
| Superset (profile `bi`) | 8088 (`SUPERSET_PORT`) | `BIND_ADDRESS` | Usuário `admin` e senha (`SUPERSET_ADMIN_PASSWORD` no `.env`) |
| Airflow (profile `orchestration`) | 8085 (`AIRFLOW_PORT`) | `BIND_ADDRESS` | Usuário `admin` e senha (`AIRFLOW_ADMIN_PASSWORD` no `.env`) |

O Spark Connect não tem autenticação: quem o alcança executa código com a chave S3 da carga de trabalho. Esse código roda em executors, que alcançam o Hive Metastore sem autenticação (controle total do catálogo), recebem o segredo de RPC do Spark e têm acesso de saída à internet. As UIs do Spark também não têm login, e o Trino também não: quem o alcança lê todas as tabelas e grava nos catálogos graváveis. Por isso elas nunca escutam em `BIND_ADDRESS`; na fase 5 passam a ser acessíveis pela rede somente através do gateway Caddy, que autentica cada requisição.

O loopback protege contra outros computadores, não contra outros usuários: o `127.0.0.1` vale por host, não por usuário, então qualquer conta ou processo local da máquina alcança esses endpoints. Mantenha a stack em um host em que você confia em todos que podem fazer login.

O PostgreSQL (5432), o Hive Metastore (9083), o RPC do Spark master (7077), o servidor de submissão REST do master (6066, desligado), a UI do worker (8081), o RPC do driver e o block manager (7078, 7079) e a UI da aplicação (4040) nunca são publicados. O mesmo vale para o servidor experimental do Unity Catalog (8080, profile `uc`): ele não tem login, então nunca é publicado e o gateway nunca o roteia ([Unity Catalog](../services/unity-catalog.md)).

O `scripts/check-pins.sh` roda na CI e em `just init`, `just up`, `just config`, `just scale-on` e `just test`; um `docker compose up` simples não o executa, então rode-o você mesmo depois de qualquer mudança no `.env` se subir a stack assim. Ele se recusa a continuar quando qualquer uma destas condições ocorre:

- `LOCAL_BIND_ADDRESS` não é um endereço de loopback (`127.0.0.0/8` ou `::1`);
- um serviço que não está na lista de serviços com autenticação nativa publica uma porta em um endereço fora do loopback, ou qualquer serviço publica em todas as interfaces (`0.0.0.0` ou `::`), o que inclui `BIND_ADDRESS=0.0.0.0`: use um endereço específico;
- um serviço publica uma das portas nunca publicadas acima;
- `PUBLIC_HOST` ou `RUSTFS_CORS_ORIGINS` contém `*`.

## Um túnel SSH até o servidor {#ssh-tunnel}

Antes do gateway, o caminho a partir de outro computador é um túnel SSH: ele leva as portas que você pedir por uma conexão criptografada, e a stack continua escutando no loopback. Execute no seu computador, com as portas padrão:

```bash
ssh -N -L 127.0.0.1:15002:127.0.0.1:15002 -L 127.0.0.1:8080:127.0.0.1:8080 -L 127.0.0.1:18080:127.0.0.1:18080 -L 127.0.0.1:8888:127.0.0.1:8888 user@server
```

Enquanto ele roda, `sc://localhost:15002` alcança o Spark Connect (veja o [Início Rápido](quickstart.md)), `http://localhost:8080` a UI do master, `http://localhost:18080` o History Server e `http://localhost:8888` o JupyterLab (entre com a `JUPYTER_PASSWORD`), como se a stack fosse local. O `-N` não abre shell; encerre o túnel com Ctrl+C. O `127.0.0.1:` no começo faz o túnel escutar só no loopback do seu computador (sem ele, o SSH pode escutar em todas as interfaces do seu computador, e qualquer pessoa da sua rede poderia usar o túnel). Se você mudou uma variável de porta no `.env` do servidor, use esse valor depois do último dois-pontos; o número depois do primeiro `127.0.0.1:` é a porta no seu computador e pode ser qualquer uma livre.

Com o profile `sql` ou `bi` no ar, acrescente o Trino e, com o `bi`, o Superset (ele escuta em `BIND_ADDRESS`, que é o loopback por padrão, então o mesmo tipo de túnel o alcança):

```bash
ssh -N -L 127.0.0.1:8082:127.0.0.1:8082 -L 127.0.0.1:8088:127.0.0.1:8088 user@server
```

O `http://localhost:8088` passa a ser o Superset (entre como `admin` com a `SUPERSET_ADMIN_PASSWORD`; o nome `localhost` é um dos que a verificação de Host dele aceita) e o `localhost:8082` é o Trino, para um cliente no seu computador.

Com o profile `orchestration` no ar, o Airflow também escuta em `BIND_ADDRESS`, então mais um encaminhamento o alcança:

```bash
ssh -N -L 127.0.0.1:8085:127.0.0.1:8085 user@server
```

O `http://localhost:8085` passa a ser o Airflow (entre como `admin` com a `AIRFLOW_ADMIN_PASSWORD`; `localhost` é um nome que a verificação de Host dele aceita).

O console e a API S3 do RustFS escutam em `BIND_ADDRESS`, que também é o loopback por padrão, então usam o mesmo tipo de túnel:

```bash
ssh -N -L 127.0.0.1:9001:127.0.0.1:9001 -L 127.0.0.1:9000:127.0.0.1:9000 user@server
```

Mantenha o console na porta 9001 do seu computador. O console só aceita requisições do navegador vindas da origem definida no CORS, que por padrão é `http://<PUBLIC_HOST>:<RUSTFS_CONSOLE_PORT>`, isto é, `http://localhost:9001` com os padrões. Se você usar outra porta local, defina `RUSTFS_CORS_ORIGINS` no `.env` do servidor com a origem que você realmente digita, por exemplo `RUSTFS_CORS_ORIGINS=http://localhost:19001`, e rode `just up`.

## Publicando o RustFS, o JupyterLab, o Superset e o Airflow na rede local {#lan}

O RustFS, o JupyterLab, o Superset e o Airflow têm autenticação própria, então são os serviços que hoje você pode servir na rede. O `BIND_ADDRESS` publica todos juntos (o Superset só quando o profile `bi` está no ar, o Airflow só quando o `orchestration` está); não há uma chave separada para um deles. No servidor, defina no `.env` o endereço e o nome do próprio servidor:

```bash
BIND_ADDRESS=192.168.1.20
PUBLIC_HOST=storage.example.lan
```

Depois rode `just up`, ou `just up bi` se você usa o Superset e `just up orchestration` se você usa o Airflow (um `just up` simples não mexe neles). O console fica em `http://storage.example.lan:9001`, porque a origem CORS dele acompanha o `PUBLIC_HOST`, o JupyterLab em `http://storage.example.lan:8888`, o Superset em `http://storage.example.lan:8088` e o Airflow em `http://storage.example.lan:8085` (as verificações de Host deles aceitam esse nome porque é o `PUBLIC_HOST`; pelo endereço IP também funcionam); para permitir vários nomes do console, liste-os (separados por vírgula) em `RUSTFS_CORS_ORIGINS`. **O tráfego é HTTP puro:** a senha root do RustFS, a senha do JupyterLab e as senhas do Superset e do Airflow cruzam a rede local em texto claro a cada login (assim como os cookies de sessão do Superset e do Airflow, os tokens de API do Airflow e as consultas que você executa), o cookie de sessão do JupyterLab e tudo o que você digita num notebook ou terminal podem ser lidos por quem estiver no caminho (um notebook executa qualquer código como o usuário do container), e todos os dados S3 ficam sem criptografia. Até o TLS chegar com o gateway da fase 5, o túnel SSH acima é o padrão recomendado, mesmo em uma rede local; publique-os assim apenas em uma rede em que você confie totalmente. Os endpoints do Spark continuam no loopback, não importa o que você defina aqui.

## Notas por tipo de host

### WSL2 {#wsl2}

- A partir do Windows no mesmo PC, as portas ficam acessíveis como `localhost`: o WSL2 encaminha por padrão as portas de loopback da distro para o Windows (`localhostForwarding` no `.wslconfig`). Nada mais é necessário para um navegador ou cliente nesse PC.
- Outro computador da rede não alcança uma stack WSL2 no modo NAT padrão, e o `BIND_ADDRESS` seria um endereço dentro da rede virtual do WSL, não o do seu PC. Para acesso a partir de outras máquinas, rode o FlumenData em um servidor Linux e use o túnel acima, ou leia o [guia de rede do WSL](https://learn.microsoft.com/windows/wsl/networking) da Microsoft sobre o modo espelhado e as regras de firewall do Windows de que ele precisa.
- Se `http://localhost:9001` não abrir no Windows, confira se a stack está saudável (`just health`) e se o `localhostForwarding` não foi desligado no `.wslconfig`; depois execute `wsl --shutdown` e inicie a distro de novo.

### Linux bare-metal

Nada é específico deste tipo de host. Use `localhost` na própria máquina, ou o procedimento de servidor acima quando você a alcança de outro computador.

### Servidor headless na rede local

Mantenha `LOCAL_BIND_ADDRESS` e `BIND_ADDRESS` no loopback e use os túneis SSH acima, ou publique o RustFS, o JupyterLab, o Superset e o Airflow como descrito, numa rede confiável. Os comandos da stack rodam em uma sessão SSH no servidor (veja a [Instalação](installation.md)).

## Próximos passos {#next-steps}

- [Arquitetura](architecture.md): as redes e o que cada serviço expõe.
- [RustFS](../services/rustfs.md): portas, credenciais e a configuração de CORS.
- [Variáveis de Ambiente](../configuration/environment.md): todas as variáveis do `.env`.
