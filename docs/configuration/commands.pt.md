# Comandos

O `justfile` na raiz do repositório é a interface de linha de comando do FlumenData. Cada receita é um invólucro fino sobre o `docker compose` ou sobre um script em `scripts/`, e todas rodam a partir da raiz do repositório, em bash, tanto no WSL2 quanto em Linux bare-metal ou num servidor da LAN. O `just` sem argumentos lista as receitas. Duas receitas privadas (`_env`, `_conf_perms`) protegem as outras: a primeira para com uma mensagem clara quando falta o `.env`, a segunda quando algum arquivo em `conf/`, `tests/`, `notebooks/`, `pipelines/` ou `dags/` não é legível por todos (veja `init`).

| Receita | O que faz |
|---|---|
| `just init` | Cria o `.env` com segredos aleatórios e os diretórios de dados |
| `just build [alvo...]` | Constrói as imagens do projeto com `docker buildx bake` |
| `just lock <imagem> [args...]` | Regenera o `uv.lock` de uma imagem |
| `just up [profile...]` | Constrói o que a stack precisa, sobe tudo e espera ficar saudável |
| `just down` | Remove containers e redes; mantém volumes e dados |
| `just ps` | Lista os containers |
| `just logs [serviço...]` | Acompanha os logs |
| `just health` | Uma linha por serviço: estado e saúde |
| `just config [--full] [profile...]` | Valida a configuração |
| `just psql [args...]` | Abre o `psql` como superusuário do PostgreSQL |
| `just trino [args...]` | Abre a CLI do Trino no container `trino` (profile `sql` ou `bi`) |
| `just scale-on`, `just scale-off` | Sobe ou derruba o worker 2 do Spark |
| `just gateway-on`, `just gateway-off` | Liga ou desliga no `.env` o modo gateway (profile `gateway` e o arquivo compose dele) |
| `just gateway-ca` | Exporta o certificado raiz do gateway e imprime a impressão digital SHA-256 dele |
| `just urls` | Imprime os endereços da stack para o modo atual |
| `just pipeline-run [nome]`, `just pipeline-dry-run [nome]` | Roda ou valida um Spark Declarative Pipeline (padrão `medallion`) |
| `just test [args do pytest...]` | Roda os smoke tests contra a stack no ar |
| `just test-notebooks [nome...]` | Roda os notebooks de exemplo, sem interface, no container `jupyterlab` |
| `just jupyter-password` | Escolhe ou troca a senha do JupyterLab; recria só o `jupyterlab` |
| `just superset-password` | Escolhe ou troca a senha do `admin` do Superset, no Superset e no `.env` |
| `just airflow-password` | Escolhe ou troca a senha do `admin` do Airflow, no banco do Airflow e no `.env` |
| `just dag-run <dag_id> [--timeout <s>]` | Roda uma DAG do Airflow até o fim e imprime o resultado |
| `just bench-data [sf]` | Gera os dados do benchmark (derivados do TPC-H, em Parquet) no bucket `bench` do RustFS |
| `just bench-create [rodada] [cenário]` | Cria o container do runner de benchmark de uma rodada e cenário, para a DAG de benchmark iniciar |
| `just bench-scenario <cenário>` | Dá ao RustFS, ao cluster Spark e ao Trino o orçamento de um cenário de benchmark (`4x4` ou `4x8`) |
| `just bench [rodada] [cenário]` | Roda uma rodada de benchmark sem o Airflow e carrega os resultados em `bench.results` |
| `just bench-load` | Carrega as linhas de resultado do volume de resultados em `bench.results` (idempotente) |
| `just bench-export` | Grava `bench.results` como CSV em `$DATA_DIR/bench/results/` |
| `just bench-reset` | Apaga os resultados do benchmark (tabela e volume de resultados), após uma confirmação |
| `just clean [--yes] [--data]` | Remove containers e redes e, com `--data`, também os dados |
| `just lint [verificação...]` | Roda as verificações de lint e consistência do CI |
| `just pins-remote [checksums] [images] [constraints]` | Confere o `versions.env` com a internet |
| `just trivyignore` | Regenera o `.trivyignore.yaml` |
| `just lock-ci` | Regenera o lock das ferramentas do CI |
| `just scan [imagem...]` | Escaneia com o Trivy as imagens construídas e a imagem do gateway Caddy |
| `just scan-upstream` | Relata (sem nunca falhar) os achados HIGH e CRITICAL do PostgreSQL, do RustFS, do Trino e do proxy do socket do Docker |
| `just test-bootstrap [chave de imagem...]` | Testa o `scripts/bootstrap-host.sh` em containers de distribuições limpas |

## Uso diário

### init

```bash
just init
```

Preparação inicial, segura para repetir. Verifica se `conf/`, `tests/`, `notebooks/`, `pipelines/` e `dags/` são legíveis por todos (os containers rodam com outros uids; um checkout com umask 027 ou 077 falha aqui, com a correção `chmod -R a+rX conf tests notebooks pipelines dags`; pelo mesmo motivo, nunca ponha uma credencial em `conf/`, que é legível por todos por projeto: os segredos ficam no `.env`), roda o `scripts/gen-secrets.sh`, cria `$DATA_DIR/rustfs`, `$DATA_DIR/notebooks` e `$DATA_DIR/gateway` com modo 700 e o marcador `$DATA_DIR/.flumendata-data`, mostra o diretório de dados resolvido e roda o `scripts/check-pins.sh`.

O `scripts/gen-secrets.sh` cria o `.env` a partir do `.env.example` só quando o `.env` não existe, preenche cada segredo vazio com um valor aleatório, define `HOST_UID` e `HOST_GID` e nunca sobrescreve um valor já definido (então uma `JUPYTER_PASSWORD` que você escolheu permanece). O `scripts/gen-secrets.sh --set CHAVE` grava uma chave, lida da entrada padrão, no `.env`, de forma atômica e mantendo o `.env` como symlink se ele for um; o `just jupyter-password`, o `just superset-password`, o `just airflow-password` e o `just gateway-on` o usam. O `scripts/gen-secrets.sh --clear CHAVE` remove a linha `COMPOSE_PROFILES` ou `COMPOSE_FILE` (um `COMPOSE_FILE=` vazio é um erro do Compose, então a linha precisa sair); o `just gateway-off` o usa. Rode de novo depois de uma atualização para acrescentar as chaves de que uma versão nova precisa: um `.env` mais antigo não tem chaves como `SPARK_AUTH_SECRET`, `JUPYTER_PASSWORD`, `TRINO_SHARED_SECRET`, as do Superset e do Airflow e `BENCH_S3_ACCESS_KEY` e `BENCH_S3_SECRET_KEY` (a chave somente leitura do runner de benchmark), e, como o Compose as lê mesmo para profiles desligados, toda receita para com uma mensagem pedindo o `just init` até que elas existam. Ele não roda como root.

### up

```bash
just up
just up scale
WAIT_TIMEOUT=900 just up scale
```

Sobe o core mais os profiles que você citar, nesta ordem: a verificação de permissões, o `scripts/check-pins.sh`, o `scripts/ci/build-plan.sh ensure <imagens>` (as imagens construídas localmente, `flumendata.local/<nome>`, dos serviços que o Compose seleciona com os profiles que você citar e o `COMPOSE_PROFILES`, vindas de `docker compose config --images`; constrói uma imagem só quando a local não está atual) e então `docker compose up -d --wait --wait-timeout "${WAIT_TIMEOUT:-300}"`. O `--wait` só retorna quando todo serviço de longa duração está saudável e todo one-shot (`postgres-init`, `storage-init`) terminou com código 0; portanto, quando o `just up` acaba, a stack está pronta. A primeira execução constrói as imagens e demora. As seguintes pulam toda imagem cuja cópia local tem a revisão das suas entradas (um commit limpo; veja [build](#build)), então não precisam de internet nem do cache de build, e imprimem `build-plan: <alvo>: up to date (<primeiros 12 caracteres da revisão>), build skipped`; uma imagem cujas entradas mudaram, ou têm alterações não commitadas, é reconstruída antes. Os profiles também podem ficar fixos com `COMPOSE_PROFILES` no `.env`; `scale`, `sql`, `bi`, `orchestration` e `gateway` existem hoje (o `just up bi` também sobe o Trino e constrói a imagem do Superset; o `just up orchestration` sobe o Airflow e constrói a imagem dele), e o experimental `uc` também (o `just up uc` sobe o servidor do Unity Catalog e constrói a imagem dele, cerca de 1 GiB a mais de limite; veja [Unity Catalog](../services/unity-catalog.md)). O `just up test` é recusado: o profile `test` pertence ao `just test`. O `just up bench` também: o container do runner é criado pelo `just bench-create` e iniciado pela DAG de benchmark. Aumente o timeout com `WAIT_TIMEOUT=900 just up` (veja [Variáveis de ambiente](environment.md)). Os profiles do `COMPOSE_PROFILES` são somados aos que você cita (senão o Compose ignoraria a variável assim que um `--profile` é dado), então o `just up bi` no modo gateway ainda sobe o gateway; o `just up gateway` é recusado, a menos que o `just gateway-on` tenha ligado o modo.

### down

```bash
just down
```

Roda `docker compose --profile '*' down --remove-orphans`: para e remove todos os containers (de todos os profiles, o runner de benchmark inclusive) e as redes. Os volumes nomeados (PostgreSQL, diretórios de trabalho do Spark, logs de tarefa do Airflow) e o `DATA_DIR` ficam, então o `just up` traz os mesmos dados de volta.

### ps

```bash
just ps
```

`docker compose ps -a` para todos os profiles, inclusive os one-shots que já terminaram.

### logs

```bash
just logs
just logs spark-connect hive-metastore
```

Acompanha as últimas 100 linhas e a saída nova de todos os serviços ou só dos que você citar. Ctrl-C encerra.

### health

```bash
just health
```

Uma tabela com serviço, estado e status. Os serviços saudáveis mostram `(healthy)`; os one-shots mostram `Exited (0)`.

### config

```bash
just config
just config scale
just config --full
```

Roda o `scripts/check-pins.sh` e valida a configuração do Compose para todos os profiles, ou só para os que você citar, sem imprimi-la, então os segredos não aparecem. O `--full` imprime o arquivo interpolado, que **contém senhas e chaves do `.env`**: não cole essa saída numa issue.

### psql

```bash
just psql
just psql -d metastore
just psql -d metastore -c '\dt'
```

Abre o `psql` dentro do container do PostgreSQL como superusuário (`POSTGRES_USER`). Os argumentos vão para o `psql`. O PostgreSQL nunca é publicado no host, então este é o caminho de entrada. Mais em [PostgreSQL](../services/postgres.md).

### trino

```bash
just trino
just trino --execute "SHOW CATALOGS"
just trino --catalog delta --execute "SHOW SCHEMAS"
```

Executa o cliente de linha de comando do Trino dentro do container `trino`. Sem argumentos abre um shell SQL; os argumentos vão para o cliente. Exige o profile `sql` ou `bi` em execução (`just up sql`). O Trino não tem senha, e um cliente no seu computador conecta na porta 8082 ([Trino](../services/trino.md)).

### pipeline-run e pipeline-dry-run

```bash
just pipeline-run
just pipeline-run medallion --full-refresh-all
just pipeline-dry-run
```

O `pipeline-run` executa um Spark Declarative Pipeline de `pipelines/<nome>/` (padrão `medallion`) pelo Spark Connect, em um container one-shot `pipeline` na rede de clientes, e precisa de uma stack no ar com o Spark Connect saudável (`just up`). Rodar de novo gera as mesmas tabelas: o exemplo cria os bancos `medallion_bronze`, `medallion_silver` e `medallion_gold` (tabelas gerenciadas, sem `LOCATION` explícito). Os argumentos extras vão para o `spark-pipelines run`. O `pipeline-dry-run` valida o pipeline no servidor sem gravar nenhuma tabela; ele ainda executa o `setup.sql` do pipeline, então cria os bancos (vazios). O profile `pipeline` é iniciado só por essas receitas: o `just up pipeline` é recusado. Dados de verdade ficam no S3, não em `pipelines/`.

### jupyter-password

```bash
just jupyter-password
```

Pede duas vezes, com prompt oculto, a senha do JupyterLab (no mínimo 16 caracteres, porque o JupyterLab não tem limitação de tentativas de login; sem espaços, aspas, `$`, `#`, barra invertida ou crase), grava no `.env` e recria só o `jupyterlab` se ele estiver rodando (caso contrário a nova senha vale no próximo `just up`). A senha nunca é impressa e nunca aparece numa linha de comando. As sessões e kernels abertos terminam quando o container é recriado.

### superset-password

```bash
just superset-password
```

Precisa do Superset rodando (`just up bi`). Pede duas vezes, com prompt oculto, a nova senha do usuário `admin` do Superset (mesmas regras do `jupyter-password`, exceto o tamanho: no mínimo 12 caracteres, sem espaços, aspas, `$`, `#`, barra invertida ou crase). Ele define a senha dentro da aplicação em execução, pelo gerenciador de segurança do próprio Superset, e depois a grava no `.env` como `SUPERSET_ADMIN_PASSWORD`, porque os smoke tests entram com esse valor. A senha trafega só pela entrada padrão e nunca é impressa. A mudança é imediata e não pede reinício; as sessões abertas continuam válidas. A UI do Superset (o menu **Settings**, canto superior direito, depois **Info** em **User**, e então "Reset my password") também troca a senha, mas deixa o `.env` com o valor antigo.

### airflow-password

```bash
just airflow-password
```

Precisa do PostgreSQL rodando (qualquer `just up`), não do próprio Airflow. Pede duas vezes, com prompt oculto, a nova senha do usuário `admin` do Airflow (mesmas regras do `jupyter-password`, exceto o tamanho: no mínimo 12 caracteres, sem espaços, aspas, `$`, `#`, barra invertida ou crase). Ele constrói a imagem do Airflow se a local não estiver atual, define a senha no banco do Airflow pelo gerenciador de segurança FAB, num container de vida curta do `airflow-init`, e depois a grava no `.env` como `AIRFLOW_ADMIN_PASSWORD`, porque os smoke tests entram com esse valor. A senha trafega só pela entrada padrão e nunca é impressa. A nova senha vale na hora; toda sessão do navegador e todo token de API emitidos antes dela terminam em cerca de 2 segundos. A UI do Airflow (o menu do usuário, "Reset my password") também troca a senha, mas deixa o `.env` com o valor antigo. Mais em [Airflow](../services/airflow.md#password).

## DAGs do Airflow

### dag-run

```bash
just dag-run example_pyspark_job
just dag-run example_delta_maintenance --timeout 900
```

Precisa do `just up orchestration` (senão termina com código 1 e diz isso). Roda uma DAG até o fim: tira a DAG da pausa se ela estiver pausada (uma execução de DAG pausada não começa), dispara uma execução, espera, imprime cada tarefa quando ela muda de estado e o resultado, e devolve a pausa como a encontrou, também em caso de falha e de Ctrl-C. Tudo acontece num só processo, num container de vida curta do `airflow-init` que entra como `admin` com a senha do `.env` (então uma senha trocada só na UI do Airflow o faz falhar: use `just airflow-password`); a ferramenta de linha de comando `airflow` não é usada, porque cada chamada dela custaria cerca de 146 MiB dentro dos 1,5 GiB do serviço. A única opção é `--timeout <segundos>` (padrão 3600). As DAGs estão em [Airflow](../services/airflow.md#example-dags).

| Código de saída | Significado |
|---|---|
| `0` | A execução teve sucesso: toda tarefa teve sucesso (uma tarefa que a própria DAG ignorou ao lado de tarefas que tiveram sucesso não muda isso: a DAG do benchmark ignora o runner do cenário que não tem container) |
| `1` | Uma tarefa falhou (o fim do log dela é impresso), ou o Airflow não está rodando |
| `2` | A receita não conseguiu fazer o seu trabalho: DAG desconhecida, erro de import no arquivo da DAG, erro de login ou da API (uma DAG desconhecida só dá esse código depois de dois minutos, porque a receita espera o arquivo ser lido), ou a execução não terminou em `--timeout` (a DAG então fica fora da pausa, porque a execução continua; a mensagem diz como pausá-la) |
| `3` | Nada falhou, mas toda tarefa foi ignorada (skipped): a DAG não fez o seu trabalho (por exemplo a `example_benchmark_trigger` antes do `just bench-create`) |

### bench-data, bench-create, bench-scenario, bench, bench-load, bench-export e bench-reset {#bench}

```bash
just bench-data [sf]                    # 1 (padrão) ou 10
just bench-create [rodada] [cenário]    # padrão: full-sf1 4x4
just bench-scenario <4x4|4x8>
just bench [rodada] [cenário]
just bench-load
just bench-export
just bench-reset [--dry-run] [--yes]
```

Os cenários são orçamentos de CPUs e memória que toda engine recebe: `4x4` (4 CPUs, 4 GiB, pensado para hosts de 16 GB; medido num host de 24 GiB) e `4x8` (4 CPUs, 8 GiB, um host de cerca de 24 GB). Os números de cada um estão em `bench/scenarios/<cenário>.env`. As regras da comparação, a ordem dos comandos e como ler os resultados estão na [metodologia do benchmark](../benchmark/methodology.md); para rodar a sua própria engine ou os seus próprios dados, veja [Adicionar uma engine](../benchmark/add-an-engine.md).

O `bench-data` gera os dados derivados do TPC-H no fator de escala 1 ou 10, em Parquet, no bucket `bench` do RustFS (precisa do `just up` antes) e leva cerca de 15 segundos na escala 1 num disco NVMe. O `bench-export` grava `bench.results` como `results-<hora UTC>.csv` em `$DATA_DIR/bench/results/` e imprime o caminho.

O `bench-create` cria o container do runner de benchmark de um cenário (`bench-runner` para o 4x4, `bench-runner-2` para o 4x8; profile `bench`) sem iniciá-lo, porque o Airflow não cria containers: a DAG de benchmark o inicia pelo [proxy do socket](../services/airflow.md#docker-proxy). A rodada é o comando do container, então rode-o de novo para trocar a rodada. Uma rodada que não é de teste rápido (smoke) é recusada se o RustFS não tiver o limite de um cenário (2 GiB), que o `bench-scenario` define; no caminho da DAG o limite registrado nos resultados é o do momento desta chamada. Um container cuja imagem ou configuração mudou é substituído; um que está rodando nunca é tocado.

O `bench-scenario` dá ao RustFS, ao cluster Spark (inteiro: driver e um worker) e ao Trino o orçamento do cenário, por variáveis só daquele comando, nunca no `.env`. O `just up` traz todos os padrões de volta: um serviço de um profile não selecionado (Trino sem `sql`, `spark-worker-2` sem `scale`) que foi alterado para um cenário é removido, e um selecionado é recriado. O `4x8` recusa um host com menos de cerca de 24 GB de memória, a menos que `BENCH_FORCE_SCENARIO=yes`.

O `bench` roda uma rodada sem o Airflow (mesmo código e mesmos arquivos de rodada) e depois carrega as linhas em `bench.results`; ele recusa enquanto um runner estiver rodando. Para os dois servidores (Spark Connect, Trino) uma instrução sem cronometragem (`SELECT count(*) FROM nation`) roda logo antes da vez do engine, com o `just bench` e com o DAG, e o seu tempo fica registrado na coluna `engine_run` (campo `warm_up`) das linhas do engine; assim "fria" significa a primeira execução de uma consulta numa sessão nova de cliente, num servidor que já executou SQL. Código de saída do `bench`: 0 a rodada rodou e suas linhas estão na tabela; 1 uma resposta foi inválida ou um engine não teve resultado bom (as linhas estão na tabela); 2 recusada; 3 o arquivo da rodada está errado; 4 a rodada rodou, mas nem todas as suas linhas foram carregadas (rode `just bench-load` de novo). O `bench-load` sai com 0 quando tudo foi carregado, 1 quando uma rodada foi pulada (nomeada no log) e 2 quando o carregador falhou. O `bench-reset` apaga os resultados (a tabela Delta `bench.results` e o volume de resultados) depois que você digita `bench-reset`; `--dry-run` só diz o que apagaria, `--yes` pula a pergunta. Ele remove todo container do projeto que referencia o volume, o Airflow inclusive (rode `just up orchestration` depois), recusa se um container de outro projeto o referencia, e mantém as exportações CSV. Mais em [Airflow](../services/airflow.md#benchmark).

## Workers do Spark

### scale-on e scale-off

```bash
just scale-on
just scale-off
```

O `scale-on` sobe o `spark-worker-2` (profile `scale`) e espera ele ficar saudável; precisa de cerca de 4,5 GiB a mais de memória. O `scale-off` o para e o remove. O `just test` detecta os workers em execução e confere se houve tarefas em cada um. A alocação dinâmica põe executores sob demanda, então o segundo worker só trabalha quando a consulta é grande o bastante para precisar dele. O que o segundo worker vale, medido, está em [Tamanho do cluster e crescimento dos dados](../guides/cluster-size.md).

Se o master do Spark reiniciar sozinho (uma falha, ou um restart fora do Compose, como `docker restart flumendata-spark-master-1`), reinicie o Spark Connect em seguida com `docker compose restart spark-connect`: o master esquece suas aplicações e o driver do Connect não se registra de novo por conta própria. Quando você reinicia o master pelo Compose, o Compose reinicia o Spark Connect por você.

## Gateway

### gateway-on e gateway-off

```bash
just gateway-on
just up bi orchestration
just gateway-off
```

O `gateway-on` liga o modo gateway: acrescenta `gateway` ao `COMPOSE_PROFILES` e escreve `COMPOSE_FILE=compose.yaml:compose/gateway-mode.yaml` no `.env` (de forma atômica, modo 600), e depois roda o `scripts/check-pins.sh`. Ele precisa antes do `just init` (o diretório de dados e os dois segredos do gateway) e não inicia nada: rode o `just up` em seguida, com os seus profiles. Pode ser repetido sem problema e mantém os outros profiles do `COMPOSE_PROFILES`. O `gateway-off` remove `gateway` do `COMPOSE_PROFILES` (os outros profiles ficam) e apaga a linha `COMPOSE_FILE`, e depois remove o container `caddy` (`docker compose --profile gateway rm -sf caddy`), então nada continua escutando em `GATEWAY_BIND_ADDRESS`; o Superset e o Airflow recuperam as portas próprias no próximo `just up`. As duas receitas são wrappers finos sobre o `scripts/gateway-mode.sh`. A autoridade certificadora fica em `$DATA_DIR/gateway`. Como usar o gateway está em [Acesso remoto](../getting-started/remote-access.md#gateway).

### gateway-ca

```bash
just gateway-ca
```

Copia o certificado raiz público da autoridade do gateway para `$DATA_DIR/gateway/flumendata-root.crt` e imprime o caminho, o assunto, a validade e a impressão digital SHA-256. Compare a impressão digital em cada cliente antes de ele confiar no arquivo ([Acesso remoto](../getting-started/remote-access.md#gateway-ca)). Ele falha até o gateway ter iniciado uma vez; a chave privada fica em `$DATA_DIR/gateway/caddy/pki` e nunca é impressa.

### urls

```bash
just urls
```

Imprime os endereços da stack para o modo atual: os endereços do gateway (`https://<PUBLIC_HOST>:<porta>/...`, com o login de cada um; o JupyterLab fica em uma porta própria, a 8447) no modo gateway, e os endereços em HTTP puro de cada porta publicada no caso contrário. Os profiles que você roda decidem quais deles respondem.

## Testes

### test

```bash
just test
just test -m "not large"
just test -k delta
```

Roda os smoke tests (`pytest` no container `tests`, na rede de clientes) contra a stack no ar e depois confere o log do Hive Metastore e, quando o `airflow` está rodando, os logs do Airflow. Quando o `caddy` está rodando, o `just test` também roda o módulo `test_15_gateway.py` num container probe (`gateway-probe`) que está só na rede `edge`, como um computador da LAN, com o certificado raiz público do gateway, e depois confere com o `scripts/ci/check-gateway-live.sh` o que a stack publica de fato (a execução da sonda é o `scripts/gateway-probe.sh`; ela roda só o `test_15_gateway.py`, então um argumento de arquivo como `just test test_03_delta.py` seleciona testes na execução principal e não quebra a sonda). Ele constrói a imagem `tests` quando a local não está atual, descobre quais workers do Spark estão rodando e se recusa a começar se não houver nenhum (rode `just up` antes). Argumentos extras vão para o pytest. A suíte escreve só sob o prefixo `fdsmoke/` e em bancos chamados `fdsmoke_*` (no Airflow, usuários temporários `fdsmoke_*` e uma execução de DAG), e remove tudo no fim, então é segura numa stack que guarda os seus dados.

Rode numa stack ociosa, ou com `-m "not large"`: o módulo `large` carrega o driver compartilhado do Spark Connect, o que atrasaria ou interromperia a sessão de outra pessoa ([detalhes](../reference/known-limitations.md#busy-stack-tests)). O código de saída é diferente de zero quando o pytest ou a verificação do log falha. O que a suíte cobre e como ela roda está em [Testes e CI](../development/testing.md).

### test-notebooks

```bash
just test-notebooks
just test-notebooks 01_quickstart.ipynb
```

Roda os notebooks de exemplo de `notebooks/examples` de cima a baixo, sem interface (`jupyter nbconvert --execute`), dentro do container `jupyterlab` no ar, pelo Spark Connect. Sem argumento roda todos; os nomes escolhem alguns. As cópias executadas vão para um diretório temporário do container, não para `notebooks/`, e os notebooks removem as tabelas que criam. Rode `just up` antes. O `02_parallelism` se adapta a um ou dois workers. O `05_engine_lab` não precisa de resultados de benchmark: sem uma rodada de referência em `bench.results` ele diz como produzir uma e termina sem erro ([Notebooks de exemplo](../guides/example-notebooks.md#notebook-05)). O `04_stress_test` é um benchmark que processa 50 milhões de linhas no tamanho padrão, então aqui ele roda como smoke test: na escala `0.02` (mude com `STRESS_SCALE=0.1 just test-notebooks 04_stress_test.ipynb`), no seu próprio banco `fd_stress_check` e com os resultados em `/tmp`, de modo que as tabelas e os resultados salvos de uma execução real ficam intactos. Não o rode durante uma execução real: as duas dividem os cores, e os tempos mudam. Cada célula pode levar no máximo 900 segundos, então use uma escala pequena aqui e o JupyterLab para uma medição de verdade.

## Limpeza

### clean

```bash
just clean
just clean --yes
just clean --data
```

Sem flags, pede que você digite `yes` e então faz o que o `just down` faz. O `--yes` pula a pergunta. O `--data` é o destrutivo: remove também **todos os volumes nomeados do projeto** (listados abaixo), o `$DATA_DIR/rustfs` (todos os objetos do RustFS), o `$DATA_DIR/notebooks` (**os seus notebooks**; os exemplos em `notebooks/examples` fazem parte do repositório e ficam) e o `$DATA_DIR/gateway` (a autoridade certificadora do gateway, então todo cliente terá de confiar em uma raiz nova depois, e o seu certificado e chave próprios em `own-tls/`: guarde uma cópia fora do `DATA_DIR`). Antes de apagar qualquer coisa, confere que o `DATA_DIR` não é `/`, o seu home, o repositório ou um diretório acima dele, e que o diretório tem o marcador `.flumendata-data` escrito pelo `just init`. Em seguida lista todo volume nomeado do projeto que existe (PostgreSQL, os resultados e os dados do benchmark, os logs do Airflow, os diretórios de trabalho do Spark) e os diretórios do `DATA_DIR` que vai apagar, e faz você digitar o caminho completo do `DATA_DIR`. Ele apaga todos eles: os resultados do benchmark (`bench-results`) não podem ser reconstruídos, então copie para fora o que quiser guardar antes de responder. Digitar qualquer coisa diferente do caminho aborta sem apagar nada. O `--data` nunca pode ser pulado, e o `--yes` não vale para ele. As imagens são mantidas nos dois casos.

## Imagens e manutenção

Estas receitas servem a quem altera o repositório; quem só roda a stack precisa de `up`, `test` e das anteriores.

### build

```bash
just build
just build stack
just build spark
just build --no-cache hive
```

Sempre constrói: roda `docker buildx bake -f docker-bake.hcl` com cada pin do `versions.env` passado como variável, por meio do `scripts/ci/build-plan.sh bake`. Alvos: `hive`, `spark`, `tests`, `jupyter`, `superset`, `airflow`, `bench`, `unitycatalog`; os grupos são `stack` (`hive`, `spark` e `jupyter`, as imagens do core) e `default` (as oito, o que o CI constrói e escaneia). O `just up` constrói as imagens dos serviços que o Compose seleciona, então o `superset` só é construído quando o profile `bi` está ativo, o `airflow` só quando o profile `orchestration` está e o `unitycatalog` só quando o `uc` está (o `just build unitycatalog` o constrói sozinho). Argumentos extras vão para o bake. Os alvos continuam sendo construídos em paralelo em uma única execução do bake, mas cada um recebe a sua própria data de build (`SOURCE_DATE_EPOCH`) e o seu label `org.opencontainers.image.revision`: o último commit que mudou o que aquela imagem consome, ou seja, `images/<imagem>`, `conf/<imagem>` (quando existe), `docker-bake.hcl` e as chaves do `versions.env` que a imagem usa. As chaves são lidas da definição do bake (um build arg tem o nome da sua chave do `versions.env`); assim, uma mudança em `images/hive` reconstrói só o Hive, o aumento de versão de uma chave que só o Spark usa deixa o Hive em paz, e um commit só de docs ou um comentário editado no `versions.env` não muda nada; uma mudança no `docker-bake.hcl` move todas as imagens. O histórico é seguido só pelo primeiro pai, então o label identifica um único conjunto de entradas: um merge que traz uma mudança nas entradas de uma imagem (um branch de tarefa, uma atualização de dependência) é ele mesmo o commit que as mudou, e depois dele a revisão é o commit do merge, e não o commit do branch; um merge que não traz nada para uma imagem não a move. Por isso o label costuma ser mais antigo que o `HEAD`. Ele exige git 2.31 ou mais novo (o script para com uma mensagem num git mais antigo) e ignora a sua configuração do git (cores, `status.showUntrackedFiles`, assinaturas, diff externo, `.gitattributes` e filtros textconv). Alterações não commitadas nessas entradas (arquivos não rastreados e ignorados inclusive) acrescentam `-dirty` à revisão, assim como uma entrada marcada com `git update-index --assume-unchanged` ou `--skip-worktree`, porque essas marcas escondem as edições do git. Sem histórico do git (um tarball) a data é fixa (2026-01-01) e a revisão é `unknown`; um clone raso dá o `HEAD` para todos os caminhos, então constrói imagens diferentes das de um clone completo.

O `just up` e o `just test` chamam o `build-plan.sh ensure`: ele pula a imagem cuja cópia local tem exatamente a revisão calculada, desde que essa revisão seja um commit limpo (um hash de commit completo, 40 caracteres hexadecimais ou 64 em um repositório SHA-256: nunca `-dirty` nem `unknown`), e constrói as outras. Ele se recusa a rodar quando `FD_SOURCE_DATE_EPOCH` ou `FD_GIT_REVISION` está definida (elas forçam um único valor em todos os alvos e existem só para o teste de cache obsoleto).

Um `docker buildx bake` direto dá a todos os alvos um mesmo epoch e uma mesma revisão, então não é o caminho suportado e o `just up` nunca deve tomar as imagens dele por atuais: se você rodar um à mão, marque-o com `GIT_REVISION=manual` (o cabeçalho do `docker-bake.hcl` tem o comando). Use o `just build`.

Para ver o que um build usaria, sem construir nada:

```bash
scripts/ci/build-plan.sh plan
scripts/ci/build-plan.sh keys hive
```

O `plan [alvo|grupo...]` imprime uma linha por imagem com o alvo, a data (epoch) e a revisão; o `keys [alvo|grupo...]` imprime as chaves do `versions.env` que cada imagem usa. O `plan` lê a definição do bake pelo `docker buildx` e também o histórico pelo `git`; o `keys` lê só a definição do bake; nenhum constrói nada. Para ver por que uma imagem está `-dirty`, rode `git status --porcelain --ignored --untracked-files=all -- images/<imagem> conf/<imagem> docker-bake.hcl`.

Para adicionar uma imagem, siga estas regras. A ferramenta que impõe cada uma está nomeada no fim do item:

- A imagem fica em `images/<nome>/`, e o alvo do bake tem o mesmo nome, com uma tag (`build-plan.sh`).
- O alvo constrói a partir do contexto `.` (sem `contexts` nomeados) com `dockerfile = "images/<nome>/Dockerfile"` (`build-plan.sh`).
- O `images/<nome>/Dockerfile.dockerignore` existe, o primeiro padrão dele é `*` (nega tudo), e todo re-include `!` começa com `images/<nome>/` ou `conf/<nome>/` e não contém `..` (`build-plan.sh`). Essa lista é o que limita as entradas: tudo que um `COPY`, um `ADD` ou um bind mount consegue ler do contexto está em `images/<nome>/` ou `conf/<nome>/`, e por isso a revisão só precisa vigiar esses diretórios e o `docker-bake.hcl`.
- O alvo não usa nenhum atributo do bake além de `args`, `attest`, `context`, `dockerfile`, `labels`, `output`, `tags`, `target` e `platforms`; em particular, nada de `secret`, `ssh`, `network` ou `entitlements` (`build-plan.sh`).
- O alvo está no grupo `default` (o CI escaneia, registra e verifica a partir dele), e no `stack` se é uma imagem do core (o `just up` constrói o que o Compose seleciona, então a imagem de um profile não precisa de grupo); todo alvo do `stack` também precisa estar no `default` (`build-plan.sh`).
- Todo build arg tem exatamente o nome da sua chave do `versions.env` (o `build-plan.sh` para diante de um arg que não é uma chave). As validações de variáveis do `docker-bake.hcl` aceitam qualquer string não vazia (uma validação que rejeita o marcador faz o `docker buildx bake --print`, e portanto o `build-plan.sh`, falhar sem citar um alvo). Labels e tags usam `${CHAVE}` diretamente, sem nenhuma função aplicada a uma chave (nada detecta este caso: ele é conferido na revisão).
- O `versions.env` não pode declarar uma chave que, ao ser exportada, muda o comportamento do shell, do Docker, do buildx, do git ou da pilha de rede e TLS, como `PATH`, `HOME`, `LD_*`, `DOCKER_HOST`, `DOCKER_DEFAULT_PLATFORM`, `DOCKER_CONTENT_TRUST*`, `BUILDX_*`, `GIT_*`, as variáveis de proxy (`HTTP_PROXY`, `NO_PROXY` e as outras, também em minúsculas), `SSL_CERT_FILE`, `SSL_CERT_DIR`, `GODEBUG` ou `TMPDIR` (`just lint versions`).
- No Dockerfile, todo estágio que tem um `RUN` declara `ARG SOURCE_DATE_EPOCH` antes dele, e nenhum estágio usa `COPY --from` de um estágio que tem um `RUN` antes do seu próprio primeiro `RUN`. São rejeitados `COPY --link --from`, `RUN --mount=type=cache`, uma diretiva `# syntax=` e um heredoc que nunca termina. Uma referência `$` em `FROM` ou `COPY --from` não é resolvida: ela é conferida contra todo estágio local que poderia casar (a verificação falha fechada), então só é uma violação quando um desses estágios tem um `RUN`, direto ou pelas bases ou cópias dele, e o `COPY` vem antes do primeiro `RUN` do estágio que copia (`just lint dockerfile-epoch`; veja [Testes e CI](../development/testing.md)).

### lock

```bash
just lock spark
just lock spark --upgrade-package pyarrow
```

Regenera o `images/<imagem>/uv.lock` a partir do `pyproject.toml`, com o `uv` travado dentro do container Python travado; o arquivo é escrito com o seu usuário. Argumentos extras vão para o `uv lock`.

### lint

```bash
just lint
just lint mkdocs bilingual
```

Roda o `scripts/ci/lint.sh` com as ferramentas travadas em containers. Sem argumento roda todas as verificações; com argumentos, só as citadas: `hadolint`, `shellcheck`, `yamllint`, `ruff`, `actionlint`, `dockerfile-epoch`, `dockerfile-apt` (todo `apt-get update` num Dockerfile tem `-o APT::Update::Error-Mode=any`, porque sem isso o apt sai com 0 quando o arquivo não pode ser alcançado), `versions`, `bench-columns` (as colunas de `bench.results` que o notebook e o dashboard do laboratório de engines listam ou leem precisam bater, em nome e tipo, com o `COLUMNS` de `bench/flumendata_bench/load.py`), `docs-versions`, `bilingual`, `trivyignore`, `renovate`, `pins`, `gateway` (o Caddyfile valida com o Caddy travado nos dois modos de certificado, escuta só de 8443 a 8447, sem porta 80, sem endpoint de administração e sem HTTP/3, e o `conf/caddy/start.sh` recusa um segredo ausente), `conf`, `relock`, `mkdocs`.

### pins-remote

```bash
just pins-remote
just pins-remote checksums
just pins-remote images
just pins-remote constraints
```

Precisa de internet e baixa algumas centenas de MB: confere o checksum de cada artefato para as duas arquiteturas de CPU (`checksums`), se cada digest de imagem é servido pelo seu registry como índice multi-arch (`images`) e se o arquivo oficial de constraints do Airflow ainda é servido com o sha256 registrado em `images/airflow/pyproject.toml` (`constraints`).

### trivyignore

```bash
just trivyignore
```

Regenera o `.trivyignore.yaml` a partir da tabela de riscos aceitos da [página de compatibilidade](../reference/compatibility.md). Rode depois de revisar essa tabela.

### lock-ci

```bash
just lock-ci
```

Regenera o `tools/ci/uv.lock`, o lock das ferramentas Python que o CI usa (mkdocs e outras).

### scan

```bash
just scan
```

Verifica o Trivy travado com o cosign e então escaneia as imagens construídas: o grupo default do bake mais a imagem do gateway Caddy (`CADDY_IMAGE`), ou os nomes de imagem que você passar (o `scripts/ci/image-list.sh` imprime o grupo do bake). Sem argumentos, a imagem do Caddy é baixada pelo digest quando não está no host, então o comando pode precisar de rede. Achados HIGH e CRITICAL falham a execução, a menos que estejam aceitos no `.trivyignore.yaml`. Precisa do `just build` antes; a imagem do Spark demora.

### scan-upstream

```bash
just scan-upstream
```

Relata os achados HIGH e CRITICAL das imagens upstream de runtime que a stack executa mas não constrói: PostgreSQL, RustFS, Trino e o proxy do socket do Docker (`POSTGRES_IMAGE`, `RUSTFS_IMAGE`, `TRINO_IMAGE`, `DOCKER_SOCKET_PROXY_IMAGE`). Baixa cada uma pelo digest, verifica o Trivy travado com o cosign e escaneia com o mesmo Trivy e o mesmo `.trivyignore.yaml` do `just scan`, em modo relatório: achados nunca fazem o comando falhar, mas um erro do Trivy, do cosign ou de um download faz. Imprime uma tabela por imagem (HIGH, CRITICAL, quantos têm correção e quantos não têm) e grava os relatórios JSON em `scan-reports/upstream/`. Precisa de rede (as imagens e a base de vulnerabilidades) e não precisa do `just build`. No CI roda toda semana, nas execuções manuais e quando o `versions.env`, os scripts do scan ou o arquivo de ignore mudam, e não bloqueia nada.

### test-bootstrap

```bash
just test-bootstrap
just test-bootstrap UBUNTU_2404_IMAGE
```

Roda os testes de função do `scripts/bootstrap-host.sh` em containers de distribuições limpas (cada release de Ubuntu e Debian que o script suporta), como root (uid 0), como o `nobody` sem privilégios (uid 65534) e como o uid 4242, que não tem entrada no `passwd`. Os argumentos são chaves do `versions.env`.
