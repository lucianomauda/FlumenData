# Superset

O Apache Superset é a ferramenta de BI da stack: o SQL Lab para explorar, gráficos e dashboards para compartilhar. Ele lê o lakehouse só pelo [Trino](trino.md), como um usuário que não pode escrever. Uma única imagem, `flumendata.local/superset:<SUPERSET_VERSION>`, construída pelo `just up bi` a partir de `images/superset`, o executa: a imagem oficial fixada (Superset 6.1.0, veja a [página de compatibilidade](../reference/compatibility.md)) mais os drivers do Trino e do PostgreSQL vindos de um arquivo de lock. A decisão sobre exposição está no [ADR-008](../adr/0008-remote-access.md).

## Iniciando {#starting}

```bash
just up bi
```

O profile `bi` inicia o Superset e, porque o Superset precisa dele, o Trino também: você não precisa nomear o `sql`. Na primeira vez, o build da imagem do Superset acontece junto. Depois o `superset-init`, um one-shot que roda a cada `just up bi` e termina quando acaba, prepara o banco do próprio Superset (`superset db upgrade`, `superset init`), cria o usuário `admin` se ele não existir e provisiona a conexão, os datasets de exemplo e o [dashboard Engine lab](#engine-lab). O `superset` só inicia depois que ele terminou com sucesso.

| Aspecto | Valor |
|---|---|
| URL | `http://localhost:8088` na máquina que roda a stack |
| Porta | 8088 (`SUPERSET_PORT`) |
| Publicado em | `BIND_ADDRESS` (`127.0.0.1` por padrão): o Superset autentica sozinho, então segue a regra dos serviços com autenticação nativa |
| Redes | Só a rede de clientes; alcança o PostgreSQL (o próprio banco `superset`) e o Trino, e não tem rota até o metastore nem até o RPC do Spark |
| Memória | Limite de 1 GiB para o `superset` (gunicorn com 2 processos de 4 threads); 768 MiB para o one-shot `superset-init` |
| Healthcheck | A página `/health` responde quando a aplicação está no ar |

## Login e senha {#password}

Abra `http://localhost:8088` e entre como `admin`. A primeira senha é o valor de `SUPERSET_ADMIN_PASSWORD` no `.env`, que o `just init` gerou de forma aleatória. Para escolher a sua **antes** do primeiro `just up bi`, escreva-a você mesmo no `.env` (12 ou mais caracteres imprimíveis, sem espaços e sem nenhum de `$ # ' " \` nem o acento grave).

O `superset-init` cria o usuário `admin` só quando ele não existe e nunca mexe na senha de um que já existe. Então o valor do `.env` é apenas a senha inicial: uma troca que você fizer depois sobrevive a todo `just up`.

Para trocar a senha depois, com o Superset rodando:

```bash
just superset-password
```

Ele pergunta duas vezes, com entrada oculta, define a nova senha dentro da aplicação em execução e a grava no `.env` como `SUPERSET_ADMIN_PASSWORD`. A troca é imediata, não precisa de reinício e não encerra as sessões abertas. Não pede a senha antiga, então também recupera uma senha esquecida. O menu do Superset (**Settings**, canto superior direito, **User**, **Info**, "Reset my password") também troca a senha, mas aí o `.env` fica com o valor antigo, que os smoke tests usam para entrar: atualize-o à mão. As regras e a receita estão em [Comandos](../configuration/commands.md#superset-password).

As sessões duram 12 horas. O autocadastro está desligado e nada é público: o usuário `admin` cria os outros usuários nas configurações do Superset.

## O que vem provisionado {#provisioned}

Nada é baixado e o `superset load-examples` nunca é executado. Em vez disso, o `superset-init` cria:

| O quê | Nome | Observações |
|---|---|---|
| Conexão de banco | `FlumenData Trino` | `trino://superset@trino:8080/delta_ro`: o Trino como o usuário `superset`, no catálogo somente leitura `delta_ro`. Não tem senha. O SQL Lab está ligado; DML, `CREATE TABLE AS`, `CREATE VIEW AS`, upload de arquivos e consultas assíncronas estão desligados |
| Dataset | `tpch_orders` | Os pedidos do catálogo `tpch` gerado pelo Trino (schema `tiny`, 15000 linhas), com `orderkey`, `custkey`, `orderstatus`, `totalprice`, `orderdate` e `orderpriority` |
| Dataset | `tpch_revenue_by_nation` | Pedidos e receita por nação e região, dos mesmos dados |
| Dataset | `daily_sales` | A tabela `medallion_gold.daily_sales` do pipeline de exemplo. Só existe depois do `just pipeline-run` e aparece no próximo `just up bi` |
| Datasets | `bench_runs`, `bench_query_engine` | Virtuais, sobre a tabela Delta `bench.results` (lida por `delta_ro`), para o laboratório de engines: as rodadas de fator de escala 1 (`full-sf1`), a rodada completa mais recente de cada cenário. Eles são criados mesmo quando a tabela ainda não existe |
| Gráficos e dashboard | Sete gráficos e o dashboard "Engine lab" (`engine-lab`) | Descritos em [O dashboard do laboratório de engines](#engine-lab) |
| Esquemas de cor | "FlumenData categorical" e "FlumenData blue" | Três cores categóricas e uma rampa de azul, a paleta do notebook `05_engine_lab`, definidos em `conf/superset/superset_config.py` |

Os dois datasets `tpch` são virtuais: o Superset guarda a consulta e a executa no Trino a cada gráfico. O próprio Superset guarda apenas seus metadados (usuários, conexões, datasets, gráficos e dashboards), no banco `superset` do PostgreSQL. Faça backup desse banco se os seus dashboards importam ([PostgreSQL](postgres.md#backup)).

A conexão e as consultas dos dois datasets `tpch` voltam aos valores provisionados a cada `just up bi`. Para mudar uma delas, faça uma cópia. Se você ligar uma chave nas configurações do Superset (por exemplo DML), a próxima partida a desliga de novo. Datasets e gráficos que você mesmo criar nunca são tocados; os objetos do laboratório de engines são a exceção, porque são reconstruídos toda vez ([abaixo](#engine-lab)).

## O dashboard do laboratório de engines {#engine-lab}

O dashboard **Engine lab** mostra os resultados do [benchmark de engines](../benchmark/methodology.md): nove engines sobre as mesmas 22 consultas, derivadas do TPC-H, sob um orçamento de CPU e memória por cenário. Ele lê a tabela `bench.results`, que o `just bench` e a DAG de benchmark preenchem, e mostra as rodadas de fator de escala 1. Abra-o em `http://localhost:8088/superset/dashboard/engine-lab/` no host que roda a stack; num servidor headless na rede local, pelo túnel SSH de [Uso pela rede local](#lan).

| Gráfico | O que mostra |
|---|---|
| Warm time per query and engine | Uma grade do tempo quente (a mediana das repetições 2 e 3), uma célula por consulta e engine |
| Ratio to the fastest engine | A mesma grade como razão em relação à engine mais rápida em cada consulta |
| Total warm time by engine | A soma sobre as consultas, os dois cenários lado a lado |
| Cold against warm | O tempo frio (repetição 1) contra o tempo quente de cada engine |
| Memory: engines inside the runner | O pico de memória residente da árvore de processos das engines que rodam dentro do container do runner |
| Memory: servers | Uma medida diferente para cada servidor: a memória amostrada da JVM do Trino, o pico cumulativo de cgroup dos workers do Spark (o driver não é contado) |
| Failed, timed-out and invalid runs | Toda execução que não é um tempo validado, inclusive `ok, scenario not confirmed` |

Quatro coisas a saber:

- **O filtro Scenario** é obrigatório e começa no primeiro cenário em ordem de nome (`4x4` antes de `4x8`) quando nada é escolhido. Ele vale para as duas grades e para "Cold against warm"; os gráficos de total e de memória mostram os dois cenários lado a lado, e a tabela de falhas lista os dois. Uma célula vazia do mapa de calor é uma consulta sem tempo quente validado num cenário confirmado; a tabela de falhas diz o motivo.
- **Ele usa a mesma regra de seleção do notebook**: a rodada `full-sf1` completa mais recente de cada cenário, as falhas sempre mostradas, e uma execução validada cujos limites de cenário não foram confirmados é listada, mas nunca desenhada como tempo. Como ler os números, e onde a comparação deixa de ser justa, está na página de [metodologia](../benchmark/methodology.md#read-results). O dashboard repete a frase exata da política de uso justo do TPC no primeiro painel.
- **Ele é reconstruído a cada `just up bi`.** Edições nos gráficos e nos datasets dele, colunas calculadas e gráficos que você acrescentar a ele se perdem. Para guardar uma mudança, use "Save as" num gráfico, ou duplique o gráfico ou o dashboard, e edite a cópia. Os gráficos usam os esquemas de cor "FlumenData categorical" e "FlumenData blue". Os dados dos gráficos ficam em cache por 5 minutos, então atualize o dashboard depois de uma rodada nova.
- **Antes da primeira rodada,** os gráficos mostram o erro do Trino de que a tabela não existe (o primeiro painel avisa). Produza uma rodada (`just bench-data 1`, `just bench-scenario 4x4`, `just bench full-sf1 4x4`, veja [Comandos](../configuration/commands.md#bench)); os gráficos funcionam assim que o carregador cria a tabela, sem um segundo `just up bi`. Em um host de 16 GB, rode a rodada sem o `bi` (veja a [metodologia](../benchmark/methodology.md#scenarios)).

O notebook `05_engine_lab` mostra os mesmos dados com mais detalhe ([Notebooks de exemplo](../guides/example-notebooks.md#notebook-05)). O dashboard e o notebook estão em inglês em todos os idiomas desta documentação: os nomes acima são os que você verá.

## Por que as escritas são recusadas {#read-only}

O Superset conecta ao Trino com um usuário próprio, o `superset`, e a conexão aponta para os catálogos **somente leitura** `delta_ro` e `hive_ro`. Duas camadas seguram:

- os conectores desses catálogos recusam toda escrita e todo procedimento de tabela (`CREATE`, `DROP`, `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `OPTIMIZE`, ...);
- as regras de acesso do Trino não dão ao usuário `superset` nenhum acesso aos catálogos graváveis `delta` e `hive`, nem o direito de alterar configurações de catálogo.

Assim, um `CREATE TABLE`, `INSERT` ou `DROP` no SQL Lab falha com um erro do Trino, e uma consulta que cita `delta.<schema>.<tabela>` é recusada. É de propósito: uma ferramenta de dashboards não deve poder danificar as tabelas. É uma proteção contra enganos e contra quem usa o Superset sem ser seu administrador. Não é uma fronteira de segurança: o Trino não tem autenticação e um administrador do Superset pode editar a conexão ([Trino](trino.md#catalogs)).

**Para escrever, use o Spark.** Notebooks e pipelines escrevem pelo Spark Connect ([JupyterLab](jupyterlab.md), `just pipeline-run`), que é o escritor principal das tabelas Delta compartilhadas. As escritas do próprio Trino, com um cliente SQL ou o `just trino`, também são possíveis, e o que esperar quando os dois escrevem uma tabela está em [Apache Spark](spark.md#two-rules). O Superset então mostra o que foi escrito, porque lê as mesmas tabelas.

## Primeira consulta e primeiro gráfico {#first-chart}

Os nomes de menu abaixo são os do Superset 6.1.0; podem variar um pouco em outra versão.

1. Abra o **SQL Lab** (menu **SQL**, **SQL Lab**) e escolha o banco `FlumenData Trino`.
2. Execute esta consulta (Ctrl+Enter ou Cmd+Enter):

    ```sql
    SELECT orderstatus, count(*) AS orders, sum(totalprice) AS revenue
    FROM tpch.tiny.orders
    GROUP BY orderstatus
    ORDER BY orderstatus
    ```

    Ela devolve três linhas: `F`, `O` e `P`, com 7304, 7333 e 363 pedidos. Suas próprias tabelas do Spark estão na mesma conexão: `SELECT * FROM delta_ro.demo.people` lê a tabela do [início rápido](../getting-started/quickstart.md). Outros catálogos são alcançados citando-os na consulta.

3. Para um gráfico, abra **Datasets**, clique em `tpch_orders` e o construtor de gráficos abre sobre esse dataset. Escolha um tipo de gráfico (por exemplo, barras), defina `orderstatus` como dimensão e `COUNT(*)` como métrica, execute (**Update chart**) e salve. Um gráfico salvo pode então ser adicionado a um dashboard.

Os resultados de uma consulta do SQL Lab são limitados a 20000 linhas, um gráfico pede 10000 linhas se não definir um limite, uma consulta do SQL Lab é interrompida após 90 segundos e uma requisição web após 100. Os dados dos gráficos ficam em cache na memória de cada processo do servidor por 5 minutos, então um gráfico repetido pode mostrar a resposta anterior por um curto tempo.

## Uso pela rede local {#lan}

O Superset publica em `BIND_ADDRESS`, que também publica o RustFS e o JupyterLab, e o tráfego é HTTP puro: a senha e o cookie de sessão trafegam em claro pela rede. De outra máquina, prefira um túnel SSH e mantenha o endereço de bind padrão:

```bash
ssh -N -L 127.0.0.1:8088:127.0.0.1:8088 user@server
```

Depois abra `http://localhost:8088` no seu próprio computador. O [Acesso remoto](../getting-started/remote-access.md#ssh-tunnel) traz o comando para vários serviços de uma vez e as notas para WSL2, Linux bare-metal e servidor headless.

Para publicar o Superset na rede local, defina no `.env` o `BIND_ADDRESS` com o endereço do servidor e o `PUBLIC_HOST` com o nome que você vai digitar, e rode `just up bi`. Três comportamentos para conhecer:

- **Um nome de host desconhecido recebe `400 Bad Request`.** O Superset recusa requisições cujo cabeçalho `Host` não seja `localhost`, `superset`, um endereço IP ou o `PUBLIC_HOST`, como defesa contra DNS rebinding (uma página web que aponta o próprio nome para o seu servidor). A resposta diz o que fazer: defina o `PUBLIC_HOST` no `.env` com o nome que você usa e rode `just up bi` (o Compose recria o Superset e, se `RUSTFS_CORS_ORIGINS` não estiver definido, também o RustFS: faça isso sem nenhum job rodando), ou abra o Superset pelo endereço IP, que sempre funciona.
- **Dez logins errados bloqueiam o login por um minuto.** Depois de 10 senhas erradas do mesmo endereço de cliente em 60 segundos, as tentativas seguintes recebem `429 Too Many Requests` até o minuto passar (a contagem é por processo do servidor, e são dois, então o teto real é o dobro). Atrás do mapeamento de portas do Docker, todos os clientes da mesma máquina compartilham um endereço, então as tentativas erradas de uma pessoa podem bloquear as outras por um minuto.
- **Não ligue uma configuração de cabeçalhos de proxy para "consertar" esse endereço compartilhado.** Enquanto a porta 8088 está publicada, qualquer cliente poderia forjar os cabeçalhos e contornar as duas proteções. Só o gateway pode ser esse proxy: no modo gateway (`just gateway-on`, [Acesso remoto](../getting-started/remote-access.md#gateway)) o Superset não publica porta nenhuma, é servido em `https://<PUBLIC_HOST>:8443/superset/` (também em `https://localhost:8443/superset/` no próprio host) e confia no endereço de cliente encaminhado só do endereço fixo do gateway, então as duas proteções contam o cliente real. A guarda de Host continua vendo o nome que o navegador usou, então o nome precisa ser `localhost`, um endereço IP ou o `PUBLIC_HOST`.

## Antes de trocar a `SUPERSET_SECRET_KEY` {#secret-key}

A `SUPERSET_SECRET_KEY` assina os cookies de sessão e criptografa as senhas das conexões de banco guardadas no Superset. O `just init` a gera. Trocá-la encerra todas as sessões e tokens de API, e as senhas já guardadas deixam de poder ser lidas. A conexão provisionada não tem senha, então não é afetada. Qualquer conexão que você adicionou com senha é. Então:

1. Anote quais conexões têm senha (a lista de conexões de banco fica em **Settings**) e apague-as.
2. Troque a chave como descrito em [Variáveis de ambiente](../configuration/environment.md#rotating-secrets) e rode `just up bi`.
3. Crie essas conexões de novo.

## Memória {#memory}

O `superset` tem limite de 1 GiB. Ele usou cerca de 430 MiB em repouso e no máximo 454 MiB durante os smoke tests completos (o pico do kernel foi 651 MiB), e o `superset-init` teve pico de 246 MiB dos seus 768 MiB. O Trino, que o `bi` também inicia, tem o próprio limite de 3 GiB. Os limites do núcleo com `bi` somam 16 GiB; o uso medido é bem menor (cerca de 4,6 GiB em repouso, com o JupyterLab incluído), e a CI roda o pipeline de exemplo e o `just test -m "not large"` no núcleo com o `bi` num runner de 16 GB a cada push (verde desde 2026-12-16). Então ele cabe num host de 16 GB sem `orchestration` nem `scale` junto; rode o módulo `large` dos testes com o `bi` parado. A tabela está no [orçamento de memória](../getting-started/host-setup.md#memory-and-profiles).

O Superset não tem Redis nem Celery: os caches ficam na memória de cada processo do servidor, não há results backend e as consultas assíncronas estão desligadas. Isso o mantém pequeno, e significa que alertas e relatórios não estão configurados.

## O que você vai notar {#display}

- **A coluna de número de linha da tabela de resultados do SQL Lab aparece vazia.** Os dados não são afetados. O motivo e os detalhes estão em [Limitações conhecidas](../reference/known-limitations.md#superset-display).
- **Mapas ficam sem tiles de fundo.** Gráficos que desenham sobre um mapa mostram seus dados sem o fundo de ruas ou de satélite, porque o navegador não pode carregar nada de fora do servidor do Superset. A mesma política impede que o pixel de estatísticas de uso do Superset chegue a terceiros. Veja [Limitações conhecidas](../reference/known-limitations.md#superset-display).

## Problemas e soluções {#problems}

| Sintoma | Causa | O que fazer |
|---|---|---|
| `400 Bad Request: unknown Host header` | Você abriu o Superset por um nome que não é o `PUBLIC_HOST` | Defina o `PUBLIC_HOST` no `.env` e rode `just up bi`, ou use o endereço IP |
| `429 Too Many Requests` ao entrar | 10 logins errados em um minuto | Espere um minuto |
| A senha do `.env` não funciona | A senha do admin foi trocada no menu do Superset, ou o `.env` foi editado depois da primeira partida; o `.env` é só o valor inicial | Rode `just superset-password` para definir uma nova nos dois lugares |
| O `just superset-password` diz que o Superset não está rodando | O `bi` está desligado | `just up bi` |
| O `just up bi` falha no `superset-init` | Um valor errado no `.env` (por exemplo `SUPERSET_ADMIN_PASSWORD` com menos de 12 caracteres) ou o Trino não está saudável | O `just logs superset-init` mostra qual passo parou; se ele nem iniciou, `just logs trino` |
| Não existe o dataset `daily_sales` | O pipeline ainda não rodou | `just pipeline-run` e depois `just up bi` (o `just logs superset-init` diz "does not exist yet") |
| Os gráficos do Engine lab dizem que a tabela não existe | Nenhuma rodada de benchmark foi carregada ainda, ou o `just bench-reset` apagou os resultados | `just bench-data 1`, `just bench-scenario 4x4`, `just bench full-sf1 4x4`; os gráficos funcionam quando as linhas são carregadas; em um host de 16 GB, rode a rodada sem o `bi` |
| Minhas edições no dashboard Engine lab sumiram | O dashboard é reconstruído a cada `just up bi` | Edite uma cópia ("Save as", ou duplique o gráfico ou o dashboard) |
| Um comando que escreve falha | A conexão é somente leitura de propósito | Escreva com o Spark ([por quê](#read-only)) |
| Uma consulta para após 90 segundos, ou um resultado para em 20000 linhas | Os limites acima | Filtre ou agregue na consulta, ou execute no Spark |
| O Superset reinicia, ou a página para de responder depois de um gráfico pesado | O limite de 1 GiB foi atingido | Reduza a consulta; o `docker stats` mostra o uso |

## Notas de segurança {#security}

O Superset publica em `BIND_ADDRESS` só porque toda requisição exige o login. Os achados aceitos do scan da sua imagem, e o que eles pedem de você (acima de tudo, nenhum results backend, nenhum tipo extra de conexão de banco, nenhuma mudança nas proteções), estão em [Limitações conhecidas](../reference/known-limitations.md#superset-image-findings).
