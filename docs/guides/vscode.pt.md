# Usando o VS Code

O VS Code pode executar os notebooks que você edita nele no servidor JupyterLab da stack, com a mesma senha. O editor é seu; o kernel é o do container `jupyterlab`, com o mesmo Python do cluster, o `pyspark-client` na versão do Spark e o `SPARK_REMOTE` já apontando para o Spark Connect. Esse é o recurso "existing Jupyter server" da extensão Jupyter da Microsoft. O servidor já vem preparado, sem nada a mudar: ele aceita um cliente que não é navegador, com o mesmo login, e continua recusando uma página web de outro site.

## Conectando {#connecting}

1. Suba a stack com `just up`. Escolha a sua senha do JupyterLab com `just jupyter-password`, se ainda não escolheu.
2. No VS Code, instale a extensão **Jupyter** (publicada pela Microsoft) e abra ou crie um arquivo `.ipynb`. Uma cópia de `notebooks/examples/01_quickstart.ipynb` é um bom primeiro teste.
3. Abra o seletor de kernel no canto superior direito do notebook: **Select Kernel**, **Select Another Kernel...**, **Existing Jupyter Server...** e informe `http://localhost:8888` (a porta é `JUPYTER_PORT`). Informe a URL **sem** `?token=`: o servidor não tem login por token.
4. Digite a senha do JupyterLab quando o VS Code pedir, dê ao servidor o nome que quiser e escolha **Python 3 (ipykernel)**.
5. Confira o kernel em uma célula. Com Spark 4.3.0 e Python 3.13 ele imprime `4.3.0 (3, 13)`, e a segunda célula devolve `10`:

    ```python
    import sys, pyspark
    print(pyspark.__version__, sys.version_info[:2])
    ```

    ```python
    import os
    from pyspark.sql import SparkSession

    spark = SparkSession.builder.remote(os.environ["SPARK_REMOTE"]).getOrCreate()
    spark.range(10).count()
    ```

Os nomes dos menus são da extensão e mudam entre as versões dela. Se o servidor não responder, confira o `just health` e o `just logs jupyterlab`. Quando você troca a senha com `just jupyter-password`, o container é recriado: seus kernels terminam e o VS Code pede a nova senha na próxima vez.

## Onde está o VS Code, por tipo de host {#hosts}

| Host | O que informar |
|---|---|
| Linux na sua própria máquina (bare-metal) | `http://localhost:8888` |
| WSL2 | Com o VS Code conectado à distro (a extensão WSL), `http://localhost:8888`, como no Linux. De uma janela comum do Windows, o `localhost` também alcança a distro pelo encaminhamento de localhost do WSL, que vem ligado por padrão ([Acesso remoto](../getting-started/remote-access.md#wsl2)) |
| Servidor headless na rede local, VS Code no seu computador | Abra antes um túnel SSH, `ssh -N -L 127.0.0.1:8888:127.0.0.1:8888 user@server`, e informe `http://localhost:8888`. Ou use o Remote-SSH do VS Code até o servidor, onde `localhost:8888` é o do próprio servidor |

Informar `http://<PUBLIC_HOST>:8888` com o `BIND_ADDRESS` em um endereço da rede local também funciona, mas então a senha e o cookie de sessão trafegam em claro pela rede: o [Acesso remoto](../getting-started/remote-access.md#lan) e o [JupyterLab](../services/jupyterlab.md#lan) explicam por que o túnel é o melhor padrão. Com o gateway ligado, o JupyterLab também fica em `https://<PUBLIC_HOST>:8447/` (TLS, origem própria); para um navegador, é o caminho para usá-lo a partir da rede local. A conexão do VS Code a esse endereço não foi testada, e o VS Code precisaria confiar antes no certificado raiz do gateway, então mantenha o túnel para o VS Code.

## O que saber antes de depender disso {#limits}

- **O kernel roda no container, não no seu computador.** Ele tem os pacotes Python da imagem (pandas, polars, DuckDB, pyarrow, matplotlib, `deltalake` e o cliente Spark) e você não consegue instalar outros, porque a imagem não tem `pip` ([JupyterLab](../services/jupyterlab.md#image)). O ambiente virtual que você escolheu no VS Code para outros trabalhos não é usado.
- **Arquivos do seu computador não são arquivos do notebook.** O kernel enxerga o sistema de arquivos do container: `notebooks/` (seu próprio trabalho, que é o `DATA_DIR/notebooks` no host), o `examples/` somente leitura e um pequeno diretório home temporário. Um caminho como `data.csv` na sua pasta de trabalho do VS Code não existe para o kernel. Coloque os dados no S3 e leia de lá, ou salve os arquivos na pasta de notebooks do host (`DATA_DIR/notebooks`, criada pelo `just init`) para que o kernel consiga abri-los ([Arquivos](../services/jupyterlab.md#files)). O arquivo do notebook em si fica onde você o abriu; ele não é copiado para dentro do container.
- **Fechar o VS Code não para o kernel.** Ele continua rodando no container, e uma célula que ainda está executando também. Kernels ociosos também mantêm a memória. O container tem limite de 1 GiB para o servidor e todos os kernels juntos, e cada notebook de cada cliente (VS Code, uma aba do navegador) é um kernel próprio. Encerre os que você não usa mais pelo painel **Running Terminals and Kernels** do JupyterLab ([Kernels e memória](../services/jupyterlab.md#kernels)). Reiniciar o container (`docker compose restart jupyterlab`, ou `just jupyter-password`) encerra todos.
- **Execuções longas funcionam, com um cuidado.** Uma execução de várias horas do notebook de teste de estresse foi feita assim. Quem faz o trabalho é o kernel, então fechar o editor ou perder a conexão não a cancela. O que o VS Code mostra quando você se conecta de novo depende da extensão, então guarde os resultados de que precisa em tabelas ou arquivos, como o notebook de teste de estresse faz com os próprios resultados ([Notebooks de exemplo](example-notebooks.md#notebook-04)).
- **Cada kernel abre a própria sessão do Spark Connect** no driver compartilhado, então valem as regras de [Dados locais pelo Spark Connect](../reference/known-limitations.md#local-data) (64 MiB para o `createDataFrame`).
