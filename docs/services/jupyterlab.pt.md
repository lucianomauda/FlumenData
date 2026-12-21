# JupyterLab

O JupyterLab é o cliente de notebooks da stack. Uma única imagem, `flumendata.local/jupyter:<SPARK_VERSION>`, construída pelo `just build` a partir de `images/jupyter`, o executa. É um cliente enxuto: os notebooks mandam o trabalho ao cluster pelo Spark Connect e leem e escrevem no S3 com a chave de workload. A decisão sobre autenticação está no [ADR-008](../adr/0008-remote-access.md) e a regra de escrita das tabelas compartilhadas no [ADR-003](../adr/0003-spark-delta-connect.md).

## Abrindo {#opening}

| Aspecto | Valor |
|---|---|
| URL | `http://localhost:8888` na máquina que roda a stack |
| Porta | 8888 (`JUPYTER_PORT`) |
| Publicado em | `BIND_ADDRESS` (`127.0.0.1` por padrão): o JupyterLab autentica sozinho, então segue a regra dos serviços com autenticação nativa |
| Redes | Só a rede de clientes; não há rota até o Hive Metastore nem até o RPC do Spark |
| Memória | Limite de 1 GiB, para o servidor e todos os kernels abertos juntos |
| Healthcheck | A página `/login` responde 200, o que acontece quando o servidor e suas extensões terminam de carregar |

O `just up` o sobe junto com o núcleo. O `just jupyter-password` mostra o endereço (`PUBLIC_HOST` e `JUPYTER_PORT` do `.env`) depois de trocar a senha. Esse endereço só funciona a partir de outra máquina se o `BIND_ADDRESS` o publicar. Em um servidor headless veja [Uso pela rede local](#lan). O VS Code também pode usar este servidor para os seus notebooks, com a mesma senha: veja [Usando o VS Code](../guides/vscode.md).

## A senha {#password}

Não há token nem modo sem autenticação: o servidor se recusa a subir sem senha, e um token na URL ou em um cabeçalho é rejeitado.

- **`just init`** grava uma `JUPYTER_PASSWORD` aleatória no `.env` na primeira vez, e só quando nenhuma está definida. Leia-a no `.env` se quiser guardá-la.
- **`just jupyter-password`** define a sua. Pergunta duas vezes, com entrada oculta, reescreve só essa linha do `.env` e recria apenas o container `jupyterlab`: as sessões e kernels abertos terminam, mas seus arquivos ficam. Se o JupyterLab não estiver rodando, a nova senha vale no próximo `just up`.

As regras, exatamente como a receita as aplica:

| Regra | Valor |
|---|---|
| Tamanho mínimo | 16 caracteres (o entrypoint se recusa a subir abaixo de 12) |
| Caracteres permitidos | Caracteres imprimíveis, sem espaços |
| Caracteres proibidos | `$` `#` `'` `"` `\` e o acento grave (são especiais em arquivos `.env` e no Compose) |

Um valor vazio, duas entradas diferentes ou um valor que quebre uma regra deixam o `.env` intocado. O entrypoint da imagem se recusa a subir com menos de 12 caracteres, então um `.env` editado à mão não consegue guardar menos que isso. O JupyterLab não tem limitação de tentativas de login, e é por isso que a receita pede 16. A senha nunca é impressa nem passada como argumento de linha de comando; o entrypoint a transforma em hash argon2 na partida e a remove do ambiente do servidor e dos kernels. Isso protege contra acidentes (um dump do ambiente, um processo filho), não contra código que roda em um kernel: veja [Notas de segurança](#security). Mais em [Comandos](../configuration/commands.md#jupyter-password) e [Variáveis de ambiente](../configuration/environment.md).

## Uso pela rede local {#lan}

O próprio servidor fala HTTP puro, então com `BIND_ADDRESS` em um endereço da rede local a senha e o cookie de sessão trafegam em claro. De outra máquina, prefira o gateway com TLS ([Acesso remoto](../getting-started/remote-access.md#gateway)), que serve o JupyterLab em `https://<PUBLIC_HOST>:8447/` (uma porta própria, portanto uma origem de navegador própria; o `http://localhost:8888/` direto no próprio host não muda), ou um túnel SSH com o endereço de bind padrão:

```bash
ssh -N -L 127.0.0.1:8888:127.0.0.1:8888 user@server
```

Depois abra `http://localhost:8888` na sua própria máquina. Use um endereço da rede local só em uma rede em que você confia, e lembre que o `BIND_ADDRESS` publica também o RustFS (e o Superset, quando o `bi` está no ar), não só o JupyterLab. O [Acesso remoto](../getting-started/remote-access.md) descreve os dois caminhos para os três tipos de host (WSL2, Linux bare-metal e servidor headless).

## Arquivos {#files}

| No navegador de arquivos | No host | Observações |
|---|---|---|
| `notebooks/` | `${DATA_DIR}/notebooks` | Seu próprio trabalho. Criado pelo `just init` (modo 700), pertence a `HOST_UID:HOST_GID`, que é também o usuário com que o container roda |
| `examples/` | `notebooks/examples` no repositório | **Somente leitura.** Copie um notebook para `notebooks/` antes de alterá-lo (botão direito no navegador de arquivos, ou `cp` em um terminal) |
| `notebooks/.jupyter-state/` | `${DATA_DIR}/notebooks/.jupyter-state` | Configurações e workspaces do JupyterLab e a identidade do git. Oculto no navegador de arquivos; sobrevive a reinícios e contém um `.gitignore` que ignora tudo dentro dele |

O diretório home (`/home/jupyter`) é um tmpfs de 64 MiB: o que você salvar fora de `notebooks/` some quando o container reinicia. O `just clean --data` apaga `${DATA_DIR}/notebooks` junto com os objetos do RustFS e todo volume nomeado do projeto (o do PostgreSQL inclusive), depois que você digita o caminho completo de `DATA_DIR`; o `just clean` sem `--data` os mantém. Copie para fora o que quiser guardar antes de limpar os dados.

## A imagem {#image}

| Contém | Não contém |
|---|---|
| JupyterLab 4 e sua extensão Git (`jupyterlab-git`, com o `git`), `ipywidgets` | Java |
| `pyspark-client`, com a mesma versão do servidor Spark (`SPARK_VERSION`) | Uma distribuição do Spark, nem o `pyspark` completo |
| pandas, polars, DuckDB, pyarrow, matplotlib, `deltalake` | `pip`; o gerenciador de extensões está desligado, então nada é instalado do PyPI |

A versão menor do Python é a do cluster (`PYTHON_VERSION`, veja a [página de compatibilidade](../reference/compatibility.md)), então as UDFs Python que o Spark Connect envia aos executores rodam no mesmo interpretador. O build falha se qualquer uma das versões divergir. `SPARK_REMOTE` vale `sc://spark-connect:15002`, que é o que o `SparkSession.builder.remote(...)` dos notebooks de exemplo usa. A sessão é um cliente fino: o trabalho roda nos executores.

## S3 a partir dos notebooks {#s3}

O container traz a chave de **workload**, de menor privilégio (nunca a conta root do RustFS), em variáveis no estilo boto: `AWS_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION` e `AWS_ALLOW_HTTP`, além de `S3_BUCKET=storage` para arquivos temporários (o bucket `lakehouse` é para tabelas). polars e `deltalake` recebem esses valores por `storage_options`; o pyarrow os recebe como argumentos de `pyarrow.fs.S3FileSystem`. O primeiro notebook mostra os dois casos ([01 Início rápido](../guides/example-notebooks.md#notebook-01)).

A partir de um notebook, escreva nas tabelas Delta compartilhadas **somente pelo Spark Connect**; polars, DuckDB e `deltalake` as leem, ou escrevem os próprios dados temporários. Essa é a regra operacional do [ADR-003](../adr/0003-spark-delta-connect.md#emenda-2026-12-15). Desde o Delta 4.5, o armazenamento recusa um commit do Spark que sobrescreveria outro, e o Spark tenta de novo. Escrever com `deltalake` ou polars em uma tabela que o Spark também está escrevendo não foi testado aqui, então ainda pode perder dados. Nada impede isso tecnicamente: a chave de workload pode escrever lá, então cabe a você seguir a regra.

!!! warning "Não imprima `os.environ`"
    Não imprima `os.environ`, nem qualquer um de seus valores, em um notebook, e principalmente não em um que você vá commitar: ele mostra a chave do S3. Limpe as saídas de um notebook antes de commitá-lo se tiver dúvida.

## A regra dos 64 MiB {#local-relation}

Dados que você monta no notebook (`spark.createDataFrame(pandas_frame)`, uma lista Python, um `VALUES` longo) passam pelo driver compartilhado do Spark Connect. Acima de 64 MiB o servidor os recusa com `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`. O caminho é gravar você mesmo os dados no S3, em Parquet, e deixar o Spark lê-los de lá, nos executores:

```python
pl.from_pandas(frame).write_parquet("s3://storage/notebooks/my-data.parquet", storage_options=s3)
df = spark.read.parquet("s3a://storage/notebooks/my-data.parquet")
```

A [página de notebooks de exemplo](../guides/example-notebooks.md#notebook-01) mostra a recusa e esse caminho com saídas reais, e as [Limitações conhecidas](../reference/known-limitations.md#local-data) explicam o limite, inclusive o caso das linhas estreitas, que fica abaixo de 64 MiB e ainda pode esgotar o heap do driver.

## Kernels e memória {#kernels}

O limite de 1 GiB cobre o servidor **e todos os kernels abertos**, e um kernel pesado pode usar centenas de MiB. Com os três primeiros notebooks de exemplo, o container teve picos de 702 a 787 MiB (o [plano](../roadmap/v2-plan.md) tem as medições). Encerre os kernels que não usa mais: menu Kernel, *Shut Down Kernel*, ou o painel *Running Terminals and Kernels* na barra lateral esquerda. Em 2026-12-14, com vários notebooks abertos durante uma execução pesada, o container estava em 878 MiB de 1 GiB.

Fechar a aba de um notebook não encerra o kernel dele, e o JupyterLab reabre as abas da última sessão, cada uma com o seu kernel. Em 2026-12-15 havia sete kernels ociosos logo depois de abrir a página; encerrá-los levou a memória não recuperável do container de 504 para 229 MiB.

Quando o limite é atingido, o Linux encerra um processo do container, em geral o maior kernel: o JupyterLab avisa que o kernel morreu e o inicia de novo, e as variáveis dele se perdem. Se o próprio servidor for encerrado, o Docker reinicia o container e todos os kernels abertos se perdem. Os arquivos salvos em `notebooks/` ficam. Kernels ociosos **não** são encerrados automaticamente: a coleta de kernels ociosos não está configurada. Isso é uma decisão do backlog (coleta de ociosos e um limite maior, contra o orçamento de memória do [plano](../roadmap/v2-plan.md)).

## Extensões do DuckDB {#duckdb-extensions}

A imagem não traz as extensões do DuckDB (`httpfs`, `delta`). Os notebooks de exemplo nunca precisam delas: entregam ao DuckDB um dataset Arrow criado pelo `deltalake`. O DuckDB, porém, pode tentar baixar uma extensão sob demanda quando uma consulta precisa de uma (por exemplo `delta_scan` ou um caminho `s3://` direto), e a configuração do servidor não desliga isso; assim, uma consulta dessas acessa a internet em tempo de execução se o container puder. É uma lacuna conhecida em relação à regra de nenhum download em tempo de execução; o backlog é embutir as extensões na imagem com checksums do `versions.env`, ou desativar a instalação automática. Até lá, leia pelo `deltalake` e pelo Arrow, como os notebooks fazem.

## Notas de segurança {#security}

O código dos notebooks e dos terminais roda com as permissões do container, com a chave S3 de workload e a capacidade de rodar jobs no cluster. Os achados aceitos do scan e o que eles pedem de você (acima de tudo, não clonar repositórios não confiáveis) estão nas [Limitações conhecidas](../reference/known-limitations.md#jupyterlab-image-findings).
