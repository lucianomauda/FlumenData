# ADR-008: Acesso remoto

| | |
|---|---|
| Status | Aceito — endereços de bind implementados na tarefa 1.1; o gateway chega com a tarefa 5.1 |
| Data | 2026-12-11 (divisão do bind decidida em 2026-12-11, onda A da fase 1) |
| Tarefas | 1.1 (variáveis e guarda), 1.6 (redes e autenticação do Spark), 1.9 (documentação do túnel SSH), 5.1 (gateway Caddy) |

## Contexto

Um servidor headless na LAN é um host de primeira classe (objetivo 4 do plano), então usuários vão acessar a stack de outro computador. Mas vários endpoints não têm autenticação própria: a UI do master do Spark, o History Server, o Spark Connect e, na fase 2, o Trino. Uma porta de Spark Connect sem autenticação na LAN deixaria qualquer dispositivo executar código com as credenciais S3 do workload. Uma variável que abre "todas as portas" é, portanto, o desenho errado.

## Decisão

1. **Três variáveis, no `.env`.**

    | Variável | Padrão | Usada por |
    |---|---|---|
    | `BIND_ADDRESS` | `127.0.0.1` | Serviços com autenticação própria (API e console do RustFS, e depois JupyterLab, Superset, Airflow) e o gateway |
    | `LOCAL_BIND_ADDRESS` | `127.0.0.1` | Endpoints sem autenticação: UI do master do Spark, Spark Connect, History Server (e depois o Trino). Deve permanecer em loopback |
    | `PUBLIC_HOST` | `localhost` | O nome que o usuário digita no navegador. Compõe as origens CORS do console e os links dos serviços que precisam de uma URL externa |

2. **Nada sem autenticação chega à LAN diretamente.** Abrir a stack para a LAN significa definir `BIND_ADDRESS` (para os serviços que têm login). Os endpoints sem autenticação ficam em loopback e são acessados de outra máquina de duas formas:
    - **Antes da fase 5:** um túnel SSH até o servidor. Veja o [guia de acesso remoto](../getting-started/remote-access.md).
    - **A partir da fase 5:** um gateway Caddy opcional (profile `gateway`) que publica em `BIND_ADDRESS`, exige autenticação, adiciona TLS, roteia as UIs e faz proxy do tráfego gRPC do Spark Connect (tarefa 5.1).
3. **A regra é imposta, não apenas documentada.** O `scripts/check-pins.sh` falha quando `LOCAL_BIND_ADDRESS` não é um endereço de loopback, quando as origens CORS contêm `*` e, na configuração que o Compose realmente resolve, quando um serviço fora da lista de serviços com autenticação nativa publica uma porta em endereço que não é loopback. Também recusa uma chave protegida definida duas vezes no `.env` e qualquer publicação das portas que nunca são publicadas (PostgreSQL 5432, Hive Metastore 9083, RPC do Spark e portas dos workers). A guarda lê o `.env` como o Compose lê, então `export KEY=`, `KEY: value`, um BOM ou uma definição no fim do arquivo não a contornam.
4. **Defesa em profundidade dentro da stack.**
    - Duas redes: `default` para clientes e `cluster` para o engine. Só o Spark Connect é um papel Spark nas duas; o metastore e o RPC do Spark ficam só em `cluster`.
    - `spark.authenticate` com um segredo aleatório (`SPARK_AUTH_SECRET`) protege o RPC do próprio Spark.
    - O servidor de submissão REST do master fica desligado, porque aceitaria aplicações sem autenticação.
    - A UI do master faz proxy reverso das UIs de workers e aplicações, então elas não precisam de porta publicada, e os endpoints de UI que alteram estado ficam desligados.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Uma variável que expõe todas as portas | Um Spark Connect ou uma UI sem autenticação na LAN é execução remota de código com as credenciais S3 |
| Publicar tudo em `0.0.0.0` e confiar no firewall | O firewall do host está fora do repositório, e os três tipos de host não compartilham um só |
| Acrescentar autenticação a cada endpoint do Spark | O Spark Connect e as UIs não têm login embutido; um gateway o acrescenta em um único lugar |
| Só túnel SSH, para sempre | Serve para um usuário. O gateway dá uma entrada amigável ao navegador, com TLS, para a LAN, por isso continua planejado |

## Consequências

Positivas:

- O padrão é seguro: uma instalação nova não expõe nada além do próprio host.
- Os estados inseguros são recusados pelo `scripts/check-pins.sh`, que roda na CI e no `just up` (um `docker compose up` puro não o executa), em vez de ficarem a cargo de quem lê a documentação.
- Os mesmos arquivos compose servem o notebook, o PC bare-metal e o servidor na LAN.

Negativas:

- Quem está em outra máquina precisa de um túnel SSH até o gateway existir, e de um forward por porta.
- O RustFS tem login próprio, então com `BIND_ADDRESS` na LAN ele fica acessível sem o gateway. As origens CORS do console seguem o `PUBLIC_HOST`, então o `PUBLIC_HOST` precisa ser o nome que o navegador usa.
- Publicar na LAN é HTTP simples: a senha root do RustFS e todos os dados cruzam a LAN em claro, então o túnel SSH é o caminho mais seguro até o TLS (tarefa 5.1).
- No WSL2, acessar as portas de loopback a partir do Windows depende do localhost forwarding do WSL ou do mirrored networking. Isso é uma nota de documentação, não código da stack.
- TLS, autenticação e proxy gRPC do Spark Connect ainda não estão implementados (tarefa 5.1).

## Implementação

- `.env.example` e `scripts/gen-secrets.sh`: as três variáveis, as variáveis de porta e os segredos.
- `compose/*.yaml`: `ports:` ligadas a `${BIND_ADDRESS:-127.0.0.1}` ou `${LOCAL_BIND_ADDRESS:-127.0.0.1}`; as duas redes em `compose.yaml`.
- `scripts/check-pins.sh`, com seus casos em `scripts/ci/test-check-pins.sh`; `tests/test_06_isolation.py` verifica o isolamento de rede do container de testes.
- `conf/spark/spark-defaults.conf`: `spark.authenticate`, `spark.master.rest.enabled false`, `spark.ui.reverseProxy`, `spark.ui.killEnabled false`.

## Referências

- Segurança do Spark: <https://spark.apache.org/docs/latest/security.html>
- Encaminhamento local de portas do OpenSSH: <https://man.openbsd.org/ssh#L>
- `basic_auth` e proxy reverso do Caddy: <https://caddyserver.com/docs/>
- [Plano, princípio P5, seção 3 e tarefa 5.1](../roadmap/v2-plan.md)
