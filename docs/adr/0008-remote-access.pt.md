# ADR-008: Acesso remoto

| | |
|---|---|
| Status | Aceito — endereços de bind implementados na tarefa 1.1; o gateway implementado na tarefa 5.1 (emendado em 2026-12-20) |
| Data | 2026-12-11 (divisão do bind decidida em 2026-12-11, onda A da fase 1; decisões G1 a G4 e G1a do gateway em 2026-12-20, fase 5) |
| Tarefas | 1.1 (variáveis e guarda), 1.6 (redes e autenticação do Spark), 1.9 (documentação do túnel SSH), 5.1 (gateway Caddy) |

## Contexto

Um servidor headless na LAN é um host de primeira classe (objetivo 4 do plano), então usuários vão acessar a stack de outro computador. Mas vários endpoints não têm autenticação própria: a UI do master do Spark, o History Server, o Spark Connect e, na fase 2, o Trino. Uma porta de Spark Connect sem autenticação na LAN deixaria qualquer dispositivo executar código com as credenciais S3 do workload. Uma variável que abre "todas as portas" é, portanto, o desenho errado.

## Decisão

1. **Quatro variáveis, no `.env`.** A fase 1 tinha três; o gateway acrescentou `GATEWAY_BIND_ADDRESS`.

    | Variável | Padrão | Usada por |
    |---|---|---|
    | `BIND_ADDRESS` | `127.0.0.1` | Serviços com autenticação própria (API e console do RustFS, JupyterLab, Superset, Airflow). HTTP puro |
    | `LOCAL_BIND_ADDRESS` | `127.0.0.1` | Endpoints sem autenticação: UI do master do Spark, Spark Connect, History Server, Trino. Deve permanecer em loopback |
    | `GATEWAY_BIND_ADDRESS` | `127.0.0.1` | O gateway Caddy e nada mais: o único serviço pensado para a LAN, porque tem TLS e um login em tudo. É separada do `BIND_ADDRESS` para que servir o gateway na rede não publique junto as portas em HTTP puro do RustFS e do JupyterLab |
    | `PUBLIC_HOST` | `localhost` | O nome que o usuário digita no navegador. Compõe as origens CORS do console, o certificado do gateway e a URL pública do Airflow |

2. **Nada sem autenticação chega à LAN diretamente.** Os endpoints sem autenticação ficam em loopback e são acessados de outra máquina de duas formas:
    - **Um túnel SSH** até o servidor. Veja o [guia de acesso remoto](../getting-started/remote-access.md#ssh-tunnel).
    - **O gateway Caddy** (profile `gateway`, tarefa 5.1), que publica em `GATEWAY_BIND_ADDRESS`, adiciona TLS, autentica cada rota e roteia as UIs e o tráfego gRPC do Spark Connect. Definir `BIND_ADDRESS` com um endereço da LAN (HTTP puro, para os serviços que têm login) continua possível e não é recomendado; o `scripts/check-pins.sh` avisa quando o modo gateway está ligado e `BIND_ADDRESS` não é loopback.
3. **A regra é imposta, não apenas documentada.** O `scripts/check-pins.sh` falha quando `LOCAL_BIND_ADDRESS` não é um endereço de loopback, quando as origens CORS contêm `*` e, na configuração que o Compose realmente resolve, quando um serviço fora da lista de serviços com autenticação nativa publica uma porta em endereço que não é loopback. Também recusa uma chave protegida definida duas vezes no `.env` e qualquer publicação das portas que nunca são publicadas (PostgreSQL 5432, Hive Metastore 9083, RPC do Spark e portas dos workers). A guarda lê o `.env` como o Compose lê, então `export KEY=`, `KEY: value`, um BOM ou uma definição no fim do arquivo não a contornam. Para o gateway, ela também verifica:
    - o `caddy` publica só em `GATEWAY_BIND_ADDRESS` e só as portas de 8443 a 8447, e quando `GATEWAY_BIND_ADDRESS` é um endereço da LAN diferente de `BIND_ADDRESS`, nenhum outro serviço publica nele;
    - o `caddy` não é root, tem sistema de arquivos raiz somente leitura, `cap_drop: ALL` e um limite de CPU;
    - o profile do gateway e o arquivo do modo andam juntos;
    - a confiança em proxy do Superset e do Airflow está ligada se e somente se o modo está ligado, com o endereço fixo do gateway e nunca `*`, e nenhuma das duas aplicações publica porta no modo;
    - `GATEWAY_PROXY_IP` está dentro de `GATEWAY_SUBNET` e fora de `GATEWAY_IP_RANGE`, e as redes `gateway` e `edge` são internas e só têm os seus membros.
4. **Defesa em profundidade dentro da stack.**
    - Duas redes para a stack: `default` para clientes e `cluster` para o engine. Só o Spark Connect é um papel Spark nas duas; o metastore e o RPC do Spark ficam só em `cluster`. O gateway acrescenta mais duas, `gateway` e `edge`, ambas internas.
    - `spark.authenticate` com um segredo aleatório (`SPARK_AUTH_SECRET`) protege o RPC do próprio Spark.
    - O servidor de submissão REST do master fica desligado, porque aceitaria aplicações sem autenticação.
    - A UI do master faz proxy reverso das UIs de workers e aplicações, então elas não precisam de porta publicada, e os endpoints mutáveis da UI ficam desligados.
5. **O gateway, como construído (decisões G1 a G4 e G1a de 2026-12-20).**
    - **G1: roteamento por caminho.** Uma porta HTTPS (`GATEWAY_PORT`, 8443) serve `/spark/`, `/history/`, `/superset/` e `/airflow/`, uma página inicial em `/` e o Spark Connect, então os clientes não precisam de nenhum nome DNS novo. Quatro serviços têm porta própria:
        - **Trino** (8444): o protocolo de cliente dele não tem prefixo de caminho e a UI web é feita para a raiz de um host (`href="/ui/assets/..."`). É uma restrição do protocolo.
        - **A API S3** (8445): o SigV4 assina o host e o caminho da requisição, então não dá para acrescentar nem remover um prefixo no meio do caminho. É uma restrição do protocolo.
        - **O console do RustFS** (8446): uma escolha de separação de origem, não uma restrição do protocolo. É o console de administração do armazenamento, então mantém uma origem própria. Evidência no código: a API de administração dele é de mesma origem (a página chama `<origem>/rustfs/admin/v3`, assinada em SigV4 pelas chaves digitadas no login), um login assinado pela 8446 funciona e uma senha errada é recusada (`tests/test_15_gateway.py`). Pela G1 uma aplicação só ganha porta própria com evidência; aqui a evidência é que o console funciona na própria porta, e o motivo da porta é a origem.
        - **JupyterLab** (8447, G1a, decisão do dono em 2026-12-20): ele executa código arbitrário e renderiza a saída dos notebooks, então é servido em `/` de uma porta própria. Sob um caminho da 8443, um script em um notebook poderia comandar o Superset e o Airflow com a sessão da mesma origem. O `/jupyter*` da 8443 responde 404, e a 8447 responde 404 para `/superset*` e `/airflow*` (os cookies deles são enviados a todas as portas do host).
    - **G2: TLS da CA interna do Caddy.** Toda porta serve TLS, e nada escuta na porta 80 nem em HTTP/3. O certificado raiz é exportado com `just gateway-ca`, com a impressão digital SHA-256, e cada cliente confia nele uma vez. A CA vive em `$DATA_DIR/gateway` (modo 700), então a raiz sobrevive a reinícios. `GATEWAY_OWN_CERT=1` usa o `cert.pem` e o `key.pem` do próprio dono. O Trino só aceita senhas sobre TLS, e esse é o motivo do TLS em tudo.
    - **G3: o Superset e o Airflow não publicam porta no modo gateway.** O modo é o profile `gateway` mais o segundo arquivo compose `compose/gateway-mode.yaml` no `COMPOSE_FILE`, ambos escritos pelo `just gateway-on`; um arquivo de sobreposição é necessário porque um profile não remove uma entrada `ports:` (veja o [ADR-005](0005-compose-include-profiles.md)). A confiança em cabeçalhos de proxy só existe nesse modo. É uma **confiança por endereço fixo**: a rede `gateway` tem uma sub-rede fixa (`GATEWAY_SUBNET`, padrão 172.30.254.0/24, definida em `compose.yaml`), uma faixa dinâmica que exclui o endereço do Caddy (`GATEWAY_IP_RANGE`, padrão 172.30.254.128/25) e o Caddy tem um endereço fixo nela (`GATEWAY_PROXY_IP`, padrão `.2`), que nenhum outro container pode tomar. O Superset e o Airflow iniciam depois do Caddy. O Caddy alcança o Superset e o Airflow pelos aliases `superset-gw` e `airflow-gw`, que existem só nessa rede, então o endereço de origem dele é sempre o fixo. O Caddy define `X-Forwarded-For` como o endereço do par TCP e descarta qualquer valor que o cliente enviou. O Superset confia nos cabeçalhos encaminhados só desse endereço (um `ProxyFix` próprio limitado a `SUPERSET_PROXY_TRUSTED_ADDR`), e o Airflow roda com `--proxy-headers` e `FORWARDED_ALLOW_IPS` igual a esse endereço, nunca `*`. Um container da rede de clientes que fale diretamente com eles não consegue forjar um endereço de cliente, e as limitações de login veem o cliente real (testado com um `X-Forwarded-For` forjado).
    - **G4: o token do Spark Connect é verificado no gateway.** O Caddy termina o TLS, aceita só `Authorization: Bearer <SPARK_CONNECT_GATEWAY_TOKEN>` (gerado pelo `scripts/gen-secrets.sh`), remove o cabeçalho e faz proxy h2c para `spark-connect:15002` sem buffer, então uma consulta longa não é cortada. Qualquer outra requisição recebe o status gRPC 16 (`UNAUTHENTICATED`). A URL do cliente é `sc://<host>:8443/;use_ssl=true;token=<token>`. O token não é verificado pelo servidor Spark (`spark.connect.authenticate.token`, `SPARK_CONNECT_AUTHENTICATE_TOKEN`) porque o `pyspark-client` só envia um token sobre TLS ou para o host chamado exatamente `localhost` (Spark 4.3.0, `python/pyspark/sql/connect/client/core.py`: o canal é seguro quando `use_ssl` está definido ou há um token, e um token em texto puro só vai para `localhost`), então um token no servidor forçaria TLS em todo cliente dentro da rede Docker (JupyterLab, Airflow, o runner do benchmark).
    - **O cabeçalho `Host` não é reescrito.** A linha do plano da 5.1 pedia que o gateway enviasse um `Host` igual ao `PUBLIC_HOST`. Isso não foi feito: a verificação estrita de referer do Flask-WTF (os formulários de login do Superset e do Airflow) compara o host do `Referer` com o da própria requisição, e o JupyterLab compara o `Origin` de um websocket com ele, então a aplicação precisa ver o nome que o navegador usou. As guardas de Host das próprias aplicações (`conf/superset/superset_config.py`, `conf/airflow/flumendata_auth.py`) aceitam `localhost`, endereços IP e o `PUBLIC_HOST`. A consequência é a regra de que **os clientes digitam o `PUBLIC_HOST`**: um nome DNS, ou o endereço do servidor na LAN quando não há DNS (então `PUBLIC_HOST` é esse endereço, e o `default_sni` serve o certificado dele a um cliente que não envia nome de servidor), ou `localhost` no servidor. O certificado nomeia `localhost`, `gateway` (o nome da sonda de testes) e o `PUBLIC_HOST`; `127.0.0.1` não é um nome suportado. Um segundo nome no certificado (o antigo `GATEWAY_EXTRA_NAME`) foi removido.
    - **Cabeçalhos que um cliente usaria para alegar um endereço ou um esquema são removidos.** Além de substituir `X-Forwarded-For`, `-Proto` e `-Host`, o gateway remove `Forwarded`, `X-Forwarded-Port`, `-Server`, `-Prefix`, `-Ssl`, `X-Real-Ip` e `X-Scheme`. O Trino respeita o `Forwarded` (`http-server.process-forwarded=true`) e o Tornado respeita `X-Real-Ip` e `X-Scheme`, então sem isso um cliente da LAN escolheria o endereço que o Trino registra. A opção `JUPYTER_TRUST_XHEADERS`, que um rascunho anterior acrescentou ao JupyterLab, não existe mais: com porta própria o JupyterLab não precisa de nenhuma.
    - **O Trino tem identidade forçada.** O Trino acredita no cabeçalho `X-Trino-User`. Depois da autenticação basic, o Caddy define esse cabeçalho como o usuário do gateway (`GATEWAY_USER`) e remove `X-Trino-Original-User`, `X-Trino-Extra-Credential` e `Authorization`, então um cliente da LAN não consegue agir como outro usuário do Trino e as regras de acesso de `conf/trino/rules.json` valem para o usuário do gateway (testado: um cliente que alega ser `superset` ou `admin` roda como o usuário do gateway). O `http-server.process-forwarded=true` faz o `nextUri` de uma consulta apontar de volta para o gateway.
    - **As UIs do Spark compartilham uma configuração.** `spark.ui.reverseProxyUrl` precisa ser idêntica em todo master, worker e driver, então o modo gateway define `SPARK_UI_REVERSE_PROXY_URL=/spark` no master, nos dois workers e no driver do Spark Connect (o `images/spark/entrypoint.sh` a acrescenta ao `spark-defaults.conf` temporário). A forma relativa funciona para qualquer nome que o cliente digitou. A consequência é que a UI é escrita para o gateway: acessada diretamente na porta 8080 ou por um túnel SSH, a UI do master aparece sem estilos e os links dela respondem 404. O History Server é servido em `/history/` por meio de `X-Forwarded-Context` e não usa essa configuração. Testes da sonda abrem a página do master, a página de cada worker e a página de jobs da aplicação do Spark Connect por `/spark/` e verificam que nenhum link sai dela.
    - **A Execution API de tarefas não é roteada.** `/airflow/execution/*` responde 404: ela é para as tarefas que rodam dentro do container do Airflow, e não há motivo para ela encarar a LAN.
    - **Os cookies são `Secure`.** Todo cookie do Superset, Airflow, Trino, console e JupyterLab recebe `Secure` no gateway.
    - **A rede Docker interna não muda.** Um container cliente em `default` ainda alcança o Spark Connect e o Trino diretamente, sem token e com qualquer nome de usuário do Trino, e o metastore sem autenticação; o Caddy entra em `default`, `cluster`, `gateway` e `edge`, então alcança todos os upstreams. O gateway protege o que vem da rede, não o que roda ao lado da stack, que é o modelo de confiança das outras decisões (condição H11 da [página de compatibilidade](../reference/compatibility.md)).
    - **Uma senha errada custa CPU, e o custo é limitado.** O gateway faz o hash da senha com bcrypt de custo 10 (o padrão do Caddy é 14) e o container `caddy` tem um limite de CPU (`GATEWAY_CPUS`, padrão 1, exigido pelo `check-pins.sh`).

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Uma variável que expõe todas as portas | Um Spark Connect ou uma UI sem autenticação na LAN é execução remota de código com as credenciais S3 |
| Publicar tudo em `0.0.0.0` e confiar em um firewall | O firewall do host está fora do repositório, e os três tipos de host não compartilham um |
| Adicionar autenticação a cada endpoint do Spark | O Spark Connect e as UIs não têm login embutido; um gateway o adiciona em um lugar só |
| Só um túnel SSH, para sempre | Serve para um usuário. O gateway dá uma entrada amigável ao navegador, com TLS, para a LAN; o túnel continua como alternativa |
| Servir o gateway em `BIND_ADDRESS` | Publicaria as portas em HTTP puro do RustFS e do JupyterLab no mesmo endereço. A `GATEWAY_BIND_ADDRESS` deixa a LAN alcançar só as portas TLS |
| Rotear por nome de host (`airflow.example.lan`, ...) | Exige um nome DNS por aplicação em todo cliente e um certificado para cada; caminhos não exigem nada disso |
| Uma porta por aplicação (origens próprias em tudo) | Mais portas para abrir e lembrar. O dono escolheu caminhos para as UIs (G1) e uma porta própria só para a que executa código, o JupyterLab (G1a) |
| JupyterLab em `/jupyter/` na 8443 | Colocava o código que um notebook executa na mesma origem de navegador do Superset, do Airflow e das UIs do Spark. Foi construído e depois substituído pela porta 8447 |
| Um certificado de CA pública (ACME) | Exige um nome DNS público e acesso de saída, que um servidor de homelab muitas vezes não tem. O espaço para certificado próprio cobre um certificado que o dono já tem |
| O token do Spark Connect no servidor Spark | O `pyspark-client` só envia um token sobre TLS ou para `localhost`, então todo cliente interno precisaria de TLS |
| Reescrever o `Host` para `PUBLIC_HOST` (a linha do plano) | Quebra a verificação de referer (CSRF) dos formulários do Superset e do Airflow e a verificação de origem de websocket do JupyterLab |
| Confiar em cabeçalhos encaminhados de qualquer endereço (`*`, ou `ENABLE_PROXY_FIX` como está) | Um container que alcance a aplicação diretamente poderia forjar o endereço do cliente e zerar a limitação de login |

## Consequências

Positivas:

- O padrão é seguro: uma instalação nova não expõe nada além do host.
- Os estados inseguros são recusados pelo `scripts/check-pins.sh`, que roda na CI e no `just up` (um `docker compose up` simples não o executa), e não deixados ao leitor da documentação.
- Os mesmos arquivos compose servem o laptop, o PC bare-metal e o servidor da LAN.
- Uma chave (`just gateway-on`, depois o endereço no `.env`) serve a stack inteira na LAN sobre TLS com um login em toda rota, e o `just gateway-off` desfaz.

Negativas, e riscos residuais do gateway:

- **O Superset, o Airflow e as UIs do Spark dividem uma origem de navegador** (`https://<PUBLIC_HOST>:8443`). Um script em um deles pode agir com a sessão do usuário nos outros: por exemplo, um XSS armazenado em uma página da UI do Spark (descrições de jobs e texto SQL são escolhidos por qualquer cliente do Spark Connect) poderia chamar o Superset ou o Airflow como o usuário autenticado. O JupyterLab (8447), o Trino (8444) e o console (8446) têm origens próprias, que é o objetivo da G1a. Esse risco foi aceito pelo dono, não removido.
- **Uma porta separada é uma origem separada, não um conjunto de cookies separado.** Os navegadores guardam cookies por nome de host, não por porta (RFC 6265, seção 8.5). Os cookies do JupyterLab (`Path=/`) são enviados às outras portas do host, inclusive aos upstreams do Superset e do Airflow na 8443, e os cookies dessas aplicações são enviados à 8447. O que separa as origens é a política de mesma origem e a verificação de `Origin` do JupyterLab (testado: a API e o websocket de kernel dele recusam a origem da porta 8443), além do 404 do gateway para `/superset*` e `/airflow*` na 8447, para que esses cookies nunca cheguem ao JupyterLab.
- **Senhas erradas custam CPU.** A autenticação basic do gateway não tem limitação de tentativas (o Caddy não tem), então cada senha errada enviada a `/spark/`, `/history/` ou ao Trino custa uma verificação bcrypt. O custo é limitado pelo limite de CPU do `caddy`: em uma enxurrada medida (600 senhas erradas, 60 por vez) o container ficou na cota, o `/healthz` levou cerca de 1,5 s em vez de 4 ms e os outros containers não foram afetados. Um limite de taxa exigiria um plugin do Caddy, isto é, outra imagem.
- **O JupyterLab também não tem limitação de tentativas de login**, na 8447 ou na 8888. A senha dele precisa continuar aleatória ou uma frase longa (o `just jupyter-password` exige 16 caracteres ou mais).
- **O endereço do cliente é tão bom quanto a sua origem.** O Caddy registra o par TCP e remove os cabeçalhos que alegam outro endereço. Um cliente que fale diretamente com o Trino na rede Docker ainda pode fazê-lo registrar qualquer endereço, porque essa rede mantém o seu modelo de confiança (condição H11).
- Cada cliente precisa confiar uma vez no certificado raiz do gateway (ou o dono fornece um certificado em que já confia). A chave privada dessa raiz, em `$DATA_DIR/gateway`, pode assinar um certificado para qualquer site em todo cliente que confia nela: ela fica fora de backups sem criptografia, e depois de `just clean --data` (que a apaga) ou de uma chave perdida a raiz antiga é removida de todos os clientes.
- Um usuário em outra máquina que não use o gateway precisa de um túnel SSH e de um encaminhamento por porta.
- O RustFS tem login próprio, então com `BIND_ADDRESS` na LAN ele é alcançável sem o gateway, em HTTP puro. As origens CORS do console acompanham o `PUBLIC_HOST`, então o `PUBLIC_HOST` precisa ser o nome que o navegador usa; no modo gateway o padrão inclui também a origem do console no gateway, e um `RUSTFS_CORS_ORIGINS` explícito precisa listá-la.
- Publicar em `BIND_ADDRESS` é HTTP puro: a senha root do RustFS e todos os dados atravessam a LAN em claro. O gateway ou o túnel SSH é o caminho mais seguro.
- A rede Docker mantém seu modelo de confiança: um container ao lado da stack alcança o Spark Connect, o Trino e o metastore sem credenciais.
- No modo gateway o Superset e o Airflow não têm porta própria, então todo cliente, o host inclusive, passa pelo gateway (`https://localhost:8443/superset/`). O túnel SSH das portas próprias deles não existe nesse modo.
- As UIs do Spark acessadas diretamente (porta 8080, um túnel SSH) ficam quebradas no modo gateway; use o gateway para elas.
- O Superset e o Airflow rodam em duas formas: em `/` normalmente, e sob um caminho no modo gateway (o JupyterLab tem uma só, em `/` na porta própria). As duas formas rodam na CI a cada push (as entradas `core`, `bi` e `orchestration` e a entrada `gateway`), e uma atualização do Superset, do Airflow, do JupyterLab ou do Caddy precisa passar pela entrada `gateway`.
- No WSL2, alcançar as portas de loopback a partir do Windows depende do encaminhamento de localhost do WSL ou da rede mirrored. Isso é uma nota de documentação, não código da stack.
- A imagem do Caddy tem achados de vulnerabilidade sem versão corrigida. Eles estão aceitos até a data de expiração da tabela, cada um com a sua nota de alcance, sob a condição H14 dos [achados aceitos](../reference/compatibility.md#achados-do-trivy-aceitos-nas-imagens-construidas). O CI escaneia a imagem em toda execução, e a tarefa 5.4 verifica de novo se há uma versão corrigida.

## Implementação

- `.env.example` e `scripts/gen-secrets.sh`: as quatro variáveis, as variáveis de porta, as configurações do gateway (`GATEWAY_CPUS`, `GATEWAY_SUBNET`, `GATEWAY_IP_RANGE`, `GATEWAY_PROXY_IP`, `GATEWAY_OWN_CERT`) e os segredos `GATEWAY_PASSWORD` e `SPARK_CONNECT_GATEWAY_TOKEN`.
- `compose/*.yaml`: `ports:` ligadas a `${BIND_ADDRESS:-127.0.0.1}`, `${LOCAL_BIND_ADDRESS:-127.0.0.1}` ou `${GATEWAY_BIND_ADDRESS:-127.0.0.1}`; as redes, inclusive a `gateway` com sub-rede fixa e `ip_range`, em `compose.yaml`.
- `compose/gateway.yaml` (o serviço `caddy`), `compose/gateway-mode.yaml` (o arquivo do modo), `conf/caddy/Caddyfile`, `conf/caddy/start.sh` (o hash da senha na partida e a origem do certificado) e `conf/caddy/www/index.html` (a página inicial).
- `justfile` e `scripts/gateway-mode.sh`: `gateway-on`, `gateway-off`, `gateway-ca`; `scripts/gateway-probe.sh` (a execução da sonda de testes); `urls`.
- `scripts/check-pins.sh`, com os casos em `scripts/ci/test-check-pins.sh`; `scripts/ci/check-gateway.sh` (a verificação de lint `gateway`: o Caddyfile valida, sem porta 80, sem endpoint de administração, sem HTTP/3, as cinco portas TLS); `scripts/ci/check-gateway-live.sh` (os binds de porta do host em uma stack rodando); `tests/test_15_gateway.py` (executado pelo `just test` em um container sonda que está só na rede `edge`, como um computador da LAN); `tests/test_06_isolation.py` verifica o isolamento de rede do container de testes.
- `conf/spark/spark-defaults.conf`: `spark.authenticate`, `spark.master.rest.enabled false`, `spark.ui.reverseProxy`, `spark.ui.killEnabled false`; `images/spark/entrypoint.sh`: `SPARK_UI_REVERSE_PROXY_URL`.
- `conf/trino/config.properties`: `http-server.process-forwarded=true`.

## Referências

- Segurança do Spark: <https://spark.apache.org/docs/latest/security.html>
- Encaminhamento local de portas do OpenSSH: <https://man.openbsd.org/ssh#L>
- `basic_auth`, proxy reverso e `tls internal` do Caddy: <https://caddyserver.com/docs/>
- RFC 6265 (cookies), seção 8.5: <https://datatracker.ietf.org/doc/html/rfc6265#section-8.5>
- [Plano, princípio P5, seção 3 e tarefa 5.1](../roadmap/v2-plan.md)
- [ADR-005](0005-compose-include-profiles.md): o arquivo do modo gateway
