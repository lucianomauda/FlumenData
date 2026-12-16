# Tamanho do cluster e crescimento dos dados

Quanto mais rápido o lakehouse fica com mais cores ou um segundo worker, e o que acontece com o tempo quando os dados crescem? Esta página responde com o [notebook 04](example-notebooks.md#notebook-04), o teste de estresse, executado em três escalas de dados e em quatro tamanhos de cluster (Spark 4.3.0 e Delta 4.5.0). Leia primeiro as conclusões; as tabelas vêm depois, e o [método e seus limites](#method) fecham a página.

## O que concluir {#conclusions}

- **Mais dados custam um pouco menos que o proporcional.** O dobro dos dados levou cerca de 1,7 vez o tempo e o triplo cerca de 2,6 vezes, em todos os tamanhos de cluster ([tabela](#growth)).
- **Um worker com 6 cores é o melhor custo-benefício.** Em comparação com o padrão (um worker, 2 cores), rodou os testes cerca de 1,8 vez mais rápido, por 3,5 GiB a mais de memória de worker (mais 1 GiB para o RustFS). Um segundo worker de 2 cores os deixou cerca de 1,5 vez mais rápidos, por 4,5 GiB a mais. Um segundo worker de 6 cores economizou só 13 a 16% do tempo de um worker de 6 cores, por 8 GiB a mais ([tabela](#sizes)).
- **O trabalho que se divide em muitas tarefas é o que mais ganha com mais cores.** De 2 para 12 cores na escala 3, uma função de tabela em Python ficou cerca de 4 vezes mais rápida e uma janela por cliente, 2,7 vezes. O que é uma tarefa só, ou passa a maior parte do tempo esperando o armazenamento, ganhou menos: 1,6 em uma janela sem `partitionBy`, 1,4 no `REORG`, 1,3 em uma varredura completa simples, 1,2 nos appends pequenos e nada em uma única partição de shuffle ([tabela](#cores)).
- **Deixe as partições de shuffle com o AQE** (execução adaptativa de consultas, ligada por padrão). No conjunto, ele não foi mais rápido que o padrão de 200, mas evita um número ruim. Forçar 1 ou 4000 partições de shuffle deixou a mesma consulta de 1,8 a 6,6 vezes mais lenta que o AQE na escala 3, e um segundo worker não salvou uma contagem de partições ruim: com 4000 partições, dois workers de 6 cores foram mais lentos que um em todas as escalas ([tabela](#shuffle)).
- **O cache só compensa depois de várias consultas.** Enchê-lo custa cerca de mais uma leitura da tabela, então são precisas de 3 a 8 consultas sobre a mesma tabela para sair na frente. No menor cluster ele não ganhou nada na escala 1, ficou mais lento que ler o Delta na escala 2 e não terminou na escala 3, o que tem uma causa e uma solução ([tabela](#cache), [causa](#cache-cause)).

## Que tamanho configurar {#sizes}

Os quatro tamanhos recebem o nome pelo total de cores. Cada worker roda um executor com todos os seus cores. O ganho é a soma dos tempos dos testes do tamanho de 2 cores dividida pela do tamanho, das [somas](#sums) sem as duas configurações de shuffle propositalmente ruins; aparece como a faixa das três escalas.

| Tamanho | Configuração | Limites de memória dos workers | Ganho | Menor memória livre do host |
|---|---|---|---|---|
| 2 cores: 1 worker × 2 cores (o padrão) | nenhuma | 4,5 GiB | 1,00 | 14,8 GiB |
| 4 cores: 2 workers × 2 cores | a configuração padrão, mais o profile `scale` | 2 × 4,5 GiB | 1,50 a 1,56 | 11,2 GiB |
| 6 cores: 1 worker × 6 cores | `SPARK_WORKER_CORES=6`, `SPARK_EXECUTOR_MEMORY=6g`, `SPARK_WORKER_MEM_LIMIT=8192m`, `RUSTFS_MEM_LIMIT=2g` | 8 GiB | 1,77 a 1,81 | 11,5 GiB |
| 12 cores: 2 workers × 6 cores | as mesmas quatro variáveis, mais o profile `scale` | 2 × 8 GiB | 2,07 a 2,15 | 4,5 GiB |

Para aplicar um tamanho, defina as variáveis no `.env` e rode `just up` (ele recria os serviços cuja configuração mudou). O segundo worker é o profile `scale`: `just up scale`, ou `just scale-on` com a stack já rodando, e o `just scale-off` o remove de novo. As variáveis e a regra que liga os dois valores de memória estão em [Variáveis de ambiente](../configuration/environment.md); as execuções usaram `8192m` para um executor de 6 GiB, um pouco acima dos `7680m` da tabela de dimensionamento de lá. Seis cores por worker passa dos 2 a 4 que essa página recomenda, e por isso o `RUSTFS_MEM_LIMIT` sobe para 2 GiB: [Memória para o armazenamento](../configuration/environment.md#storage-memory) explica por que o RustFS precisa de mais memória conforme os cores crescem.

"Menor memória livre do host" é o mínimo de memória que o host informou como disponível durante as execuções das escalas 1 a 3, num host com 24 GB para o Linux. O tamanho de 12 cores deixou 4,5 GiB, então exige um host deste tamanho ou maior; o padrão cabe num host de 16 GB ([orçamento de memória](../getting-started/host-setup.md#memory-and-profiles)).

## Como o tempo cresce com os dados {#growth}

A escala define o número de linhas. O número de arquivos acompanha as linhas e não os cores, então todos os tamanhos de cluster leem e gravam os mesmos arquivos.

| Escala | Linhas de `sales` (milhões) | Tamanho de `sales` (GiB) | Arquivos de `sales` | Linhas de `customers` (milhões) | Arquivos de `sales` depois do `MERGE` |
|---|---|---|---|---|---|
| 1 | 50 | 1,3 | 17 | 2 | 34 |
| 2 | 100 | 2,7 | 34 | 4 | 67 |
| 3 | 150 | 4,0 | 50 | 6 | 100 |

Soma dos 49 testes que terminaram em todas as escalas e em todos os tamanhos, sem as duas configurações ruins de shuffle:

| Tamanho | Escala 1 (min) | Escala 2 (min) | Escala 3 (min) | Escala 2 ÷ escala 1 | Escala 3 ÷ escala 1 |
|---|---|---|---|---|---|
| 2 cores | 12,2 | 21,1 | 31,5 | 1,73 | 2,58 |
| 4 cores | 8,1 | 13,7 | 20,6 | 1,69 | 2,54 |
| 6 cores | 6,8 | 11,9 | 17,7 | 1,74 | 2,60 |
| 12 cores | 5,9 | 10,0 | 15,0 | 1,70 | 2,54 |

Com as duas configurações ruins na soma, as razões ficam menores (escala 3 ÷ escala 1 de 2,11 a 2,41), porque o teste de 4000 partições é quase todo custo fixo.

### Somas de cada escala {#sums}

As somas incluem os testes que são idênticos nos quatro tamanhos e terminaram em todos eles naquela escala (58, 57 e 55 testes). Sete testes cujo número de partições ou de tarefas acompanha os cores ficam de fora; incluí-los muda um ganho em cerca de 0,1, no máximo. "As duas ruins" são `AQE off, 1 shuffle partition` e `AQE off, 4000 shuffle partitions` (seção 6 do notebook), que são lentas propositalmente e dominam o total. A execução inteira é o tempo desde a reinicialização da stack até o fim do notebook; a execução de 2 cores da escala 3 inclui cerca de 10 minutos de espera pelo [passo do cache](#cache).

| Escala | Medida | 2 cores | 4 cores | 6 cores | 12 cores |
|---|---|---|---|---|---|
| 1 | Execução inteira (min) | 23,4 | 17,1 | 13,2 | 13,7 |
| 1 | Todos os testes (min) | 20,4 | 14,7 | 11,3 | 12,0 |
| 1 | As duas ruins (min) | 7,0 | 5,8 | 3,9 | 5,6 |
| 1 | Sem as duas ruins (min) | 13,4 | 9,0 | 7,5 | 6,5 |
| 1 | Ganho sem as duas ruins | 1,00 | 1,50 | 1,80 | 2,08 |
| 2 | Execução inteira (min) | 37,1 | 25,6 | 21,2 | 20,6 |
| 2 | Todos os testes (min) | 32,3 | 22,2 | 18,4 | 17,9 |
| 2 | As duas ruins (min) | 9,0 | 7,3 | 5,5 | 7,1 |
| 2 | Sem as duas ruins (min) | 23,2 | 14,9 | 12,9 | 10,8 |
| 2 | Ganho sem as duas ruins | 1,00 | 1,56 | 1,81 | 2,15 |
| 3 | Execução inteira (min) | 61,1 | 36,3 | 31,9 | 29,8 |
| 3 | Todos os testes (min) | 44,1 | 30,7 | 26,9 | 25,3 |
| 3 | As duas ruins (min) | 10,9 | 8,9 | 8,1 | 9,2 |
| 3 | Sem as duas ruins (min) | 33,3 | 21,8 | 18,9 | 16,1 |
| 3 | Ganho sem as duas ruins | 1,00 | 1,53 | 1,77 | 2,07 |

Pelas linhas "sem as duas ruins", um segundo worker tira esta fatia do tempo: 33%, 36% e 35% com workers de 2 cores (4 cores contra 2), e 13%, 16% e 15% com workers de 6 cores (12 cores contra 6), nas escalas 1, 2 e 3. Contando as duas configurações ruins, o segundo worker de 6 cores parece pior (12,0 min contra 11,3 na escala 1), mas essa diferença está no teste de 4000 partições, que levou 250, 272 e 299 s com 12 cores contra 154, 172 e 212 s com 6, nas escalas 1, 2 e 3. Ela se repete em todas as escalas, então não é ruído; veja [Partições de shuffle](#shuffle).

## O que ganha com mais cores {#cores}

Segundos por teste na escala 3, e o ganho de 2 para 12 cores nas escalas 3 e 1. As primeiras linhas se dividem em muitas tarefas; as últimas são uma tarefa só, ou esperam o armazenamento.

| Teste (seção do notebook) | 2 cores | 4 cores | 6 cores | 12 cores | Ganho, escala 3 | Ganho, escala 1 |
|---|---|---|---|---|---|---|
| UDTF em Python (11) | 48,9 | 27,1 | 18,8 | 11,9 | 4,1 | 3,8 |
| `count(DISTINCT customer_id)`, exato (5) | 40,4 | 25,5 | 24,3 | 15,1 | 2,7 | 3,7 |
| Janela `row_number`, `lag`, soma acumulada por cliente (10) | 154,0 | 93,2 | 73,3 | 57,9 | 2,7 | 2,9 |
| Escrever `sales` em Delta (4) | 77,8 | 50,2 | 37,4 | 32,6 | 2,4 | 2,8 |
| Ordenação global com AQE (7) | 115,9 | 70,0 | 70,3 | 46,3 | 2,5 | 2,9 |
| `OPTIMIZE ... ZORDER BY` (13) | 224,3 | 139,2 | 130,3 | 112,6 | 2,0 | 2,3 |
| `MERGE` (13) | 204,3 | 143,2 | 125,7 | 110,9 | 1,8 | 1,8 |
| `sum(price * qty)`, varredura completa (5) | 9,0 | 7,1 | 7,3 | 6,9 | 1,3 | 1,6 |
| `rank()` sobre uma janela sem `partitionBy` (10) | 57,8 | 39,3 | 38,4 | 36,2 | 1,6 | 1,3 |
| `DELETE` com deletion vectors (13) | 9,4 | 7,3 | 6,0 | 6,4 | 1,5 | 1,5 |
| Compactação do `OPTIMIZE` (13) | 8,5 | 6,0 | 4,7 | 5,2 | 1,6 | 1,8 |
| 30 appends pequenos, um commit cada (13) | 23,0 | 18,1 | 15,8 | 18,6 | 1,2 | 1,2 |
| `REORG TABLE ... APPLY (PURGE)` (13) | 83,4 | 63,9 | 51,0 | 58,2 | 1,4 | 1,0 |
| SHA-256 de 60 milhões de linhas em 1 partição (2) | 13,8 | 12,3 | 13,3 | 13,4 | 1,0 | 0,9 |

O ganho na escala 1 da linha do SHA-256 é para 20 milhões de linhas, o tamanho que essa escala usa. A última linha é o controle: uma partição é uma tarefa, que usa um core, então os outros cores não mudam nada. O `REORG` na escala 1 levou 32,4, 33,6, 34,1 e 33,3 s nos quatro tamanhos: é quase todo um passo único que não cresce com os cores.

## Partições de shuffle {#shuffle}

A seção 6 do notebook roda a mesma agregação com o AQE desligado e um número fixo de partições de shuffle, e depois com o AQE ligado. Segundos, nas três escalas:

| Escala | Configuração | 2 cores | 4 cores | 6 cores | 12 cores |
|---|---|---|---|---|---|
| 1 | AQE ligado (parte de 200, agrupa) | 44,2 | 22,7 | 22,3 | 14,0 |
| 1 | AQE desligado, 200 partições (o padrão) | 37,1 | 23,8 | 16,6 | 13,0 |
| 1 | AQE desligado, tantas partições quanto cores | 47,0 | 26,5 | 18,8 | 11,0 |
| 1 | AQE desligado, 1 partição | 88,4 | 75,0 | 78,5 | 84,2 |
| 1 | AQE desligado, 4000 partições | 332,1 | 270,6 | 154,2 | 249,9 |
| 2 | AQE ligado (parte de 200, agrupa) | 79,1 | 45,0 | 42,0 | 26,7 |
| 2 | AQE desligado, 200 partições (o padrão) | 83,7 | 45,0 | 42,0 | 28,9 |
| 2 | AQE desligado, tantas partições quanto cores | 93,9 | 62,1 | 44,9 | 43,8 |
| 2 | AQE desligado, 1 partição | 159,9 | 145,1 | 159,5 | 154,0 |
| 2 | AQE desligado, 4000 partições | 382,7 | 290,0 | 172,4 | 271,5 |
| 3 | AQE ligado (parte de 200, agrupa) | 125,6 | 75,1 | 71,5 | 44,9 |
| 3 | AQE desligado, 200 partições (o padrão) | 112,3 | 69,2 | 66,5 | 45,0 |
| 3 | AQE desligado, tantas partições quanto cores | 138,9 | 95,2 | 72,9 | 71,4 |
| 3 | AQE desligado, 1 partição | 230,5 | 214,9 | 273,9 | 253,3 |
| 3 | AQE desligado, 4000 partições | 420,7 | 318,2 | 211,6 | 298,6 |

Uma partição é uma tarefa, então ela não usa os cores que você acrescenta (na escala 3 foi mais lenta com 6 e 12 cores do que com 2). Quatro mil partições são milhares de tarefas minúsculas, em que o custo de agendamento domina. O AQE ficou entre 8% mais rápido e 34% mais lento que o padrão de 200, em uma execução de cada. A vantagem dele aqui é que você não precisa escolher um número.

Com 4000 partições, dois workers de 6 cores foram mais lentos que um em todas as escalas, em três execuções separadas. Um segundo worker não salva uma contagem de partições ruim. A causa não foi investigada; uma explicação provável, não uma constatação, é que com dois workers parte dos milhares de pequenos blocos de shuffle precisa ser buscada no outro executor.

## O cache {#cache}

A seção 12 roda a mesma consulta sobre `sales` três vezes: direto do Delta, enchendo o cache (`persist(MEMORY_AND_DISK)`), e a partir do cache. Segundos, e o número de consultas depois do qual encher o cache mais ler dele supera ler do Delta todas as vezes (o tempo de enchimento dividido pelo tempo que cada consulta economiza):

| Escala | Tamanho | Do Delta | Encher o cache | Do cache | Consultas para empatar |
|---|---|---|---|---|---|
| 1 | 2 cores | 11,1 | 13,5 | 11,0 | mais de 100 |
| 1 | 4 cores | 8,0 | 8,3 | 6,8 | 6,8 |
| 1 | 6 cores | 6,3 | 6,3 | 4,9 | 4,6 |
| 1 | 12 cores | 5,1 | 4,9 | 4,3 | 5,8 |
| 2 | 2 cores | 20,4 | 28,3 | 36,7 | nunca: mais lento que o Delta |
| 2 | 4 cores | 14,0 | 14,5 | 11,7 | 6,3 |
| 2 | 6 cores | 11,3 | 11,2 | 9,4 | 5,9 |
| 2 | 12 cores | 9,7 | 9,2 | 7,9 | 5,0 |
| 3 | 2 cores | 35,0 | não terminou | não rodou | inviável |
| 3 | 4 cores | 23,3 | 21,9 | 20,1 | 7,0 |
| 3 | 6 cores | 18,0 | 16,6 | 15,8 | 7,5 |
| 3 | 12 cores | 17,6 | 15,2 | 12,9 | 3,2 |

O que aconteceu no tamanho de 2 cores na escala 3: o passo que enche o cache não terminou. O executor ficou sem heap do Java e foi substituído, o passo recomeçou, e isso se repetiu até o limite de tempo do próprio notebook (`CACHE_LIMIT_S`, 600 s) cancelá-lo. O notebook registrou esse passo e o seguinte, que lê do cache, como inviáveis, e seguiu com as outras seções. O Spark contou 66 tarefas com falha nessa execução; as outras onze execuções das escalas 1 a 3 contaram entre 2 e 13 (quase todas de propósito, no teste de novas tentativas).

### Por que não terminou, e o que fazer {#cache-cause}

O notebook faz o cache com `persist(StorageLevel.MEMORY_AND_DISK)`. No PySpark e no Spark Connect essa constante é o nível **serializado**; o `df.cache()` e o `StorageLevel.MEMORY_AND_DISK_DESER` não são, e não foram afetados. Um bloco serializado é escrito em pedaços de `spark.storage.unrollMemoryThreshold`, 1 MiB por padrão. O coletor de lixo da JVM (G1) trata um objeto maior que metade de uma região do heap como *humongous* e lhe dá regiões inteiras. As regiões têm 1 MiB até um heap de 2 GiB, 2 MiB com 3 a 4 GiB e 4 MiB a partir de 5 GiB, então em um executor de 3 GiB cada pedaço de 1 MiB ocupa 2 MiB de heap enquanto o Spark conta 1 MiB. O heap enche quando o Spark acredita guardar cerca de 1,4 GiB do seu limite de armazenamento de 1,62 GiB, então o Spark nunca despeja nem grava em disco, o executor morre com `java.lang.OutOfMemoryError: Java heap space` (código de saída 3) e o master inicia outro.

Nada padrão encerra esse ciclo: as tarefas que já tinham terminado no executor morto são executadas de novo sem contar como falhas, e cada executor substituto se registra antes que o master tenha contado dez falhas seguidas. Só o limite de tempo do próprio notebook encerrou. O mesmo efeito explica o caso lento da escala 2 no tamanho de 2 cores (36,7 s a partir do cache contra 20,4 s do Delta): ali o cache coube, mas encheu tanto o heap que o coletor de lixo tomou cerca de metade do tempo. Explica também por que os outros tamanhos funcionaram: com dois workers de 2 cores cada executor guarda metade do cache, e com executores de 6 GiB as regiões têm 4 MiB.

O que fazer:

- **Faça o cache com `df.cache()`** (ou `StorageLevel.MEMORY_AND_DISK_DESER`) em vez de `persist(StorageLevel.MEMORY_AND_DISK)`. O que não cabe na memória é gravado no disco local do worker.
- **A plataforma agora tem uma proteção para o resto.** O `conf/spark/spark-defaults.conf` define `spark.storage.unrollMemoryThreshold` em 256 KiB, então um pedaço nunca é humongous, e a seção de cache da [página do Apache Spark](../services/spark.md#caching) descreve o sintoma e a configuração. É uma configuração de executor: uma sessão do Spark Connect não consegue alterá-la.

**O que esta página mediu e o que não mediu.** O benchmark rodou com o padrão antigo de 1 MiB, então o caso que falhou acima é esse padrão. Em uma execução separada e única (fora do benchmark), em um executor de 3 GiB com 2 cores e as 150 milhões de linhas da escala 3, os mesmos passos de cache com pedaços de 256 KiB terminaram: 46,7 s do Delta, 38,2 s para encher o cache e 37,7 s a partir do cache. Com `df.cache()` os mesmos passos levaram 49,6, 38,4 e 34,5 s. Esta execução usou outra tabela com as mesmas linhas, e a leitura do Delta foi mais lenta que a da tabela acima (46,7 s contra 35,0 s), então não compare as duas. Uma execução de cada, então diferenças de poucos segundos são ruído. O benchmark não foi repetido: a tabela acima ainda mostra a falha, e todas as suas linhas de cache foram medidas com o padrão antigo.

## Método e limites {#method}

**O que foi executado.** O notebook 04 rodou sem interface, uma vez para cada uma das 3 escalas × 4 tamanhos, com a stack reiniciada entre as execuções e o tamanho tomado do ambiente antes do `just up`: 2 cores por worker usaram o par de memória padrão (executor de 3 GiB, limite do worker de 4608 MiB), 6 cores por worker usaram 6 GiB e 8192 MiB. A memória do executor é também a memória que o worker oferece, então cada worker abriga exatamente um executor. Todas as execuções tinham as mesmas versões do Spark e do Delta, e por isso a seção 17 comparou todas elas. Para repetir um tamanho, rode o notebook com o mesmo `SCALE`; a seção 17 imprime a comparação com os outros tamanhos que você salvou.

**O que são os números.** As somas e razões desta página são calculadas a partir dos resultados salvos das execuções, teste a teste. Um "teste" é um passo cronometrado do notebook; o aquecimento (cerca de 28 s com 2 cores e 14 s com 12) e o teste que cancela uma consulta (menos de 0,3 s) estão nas somas; sem eles os ganhos não mudam.

**Limites.**

- **Cada tamanho rodou uma vez.** Diferenças de poucos por cento não significam nada, e um único teste pode variar mais que isso.
- **A escala 0.02 foi só um smoke test** para conferir que todos os tamanhos iniciam e terminam; os tempos dela não estão nesta página.
- **Todos os containers dividem um só host** com 32 threads e 24 GB de memória para o Linux (sob o WSL2): os workers, o RustFS, o Spark Connect, o metastore e o JupyterLab. Um segundo worker aqui é outro processo na mesma máquina, com o mesmo disco e a mesma largura de banda de memória e sem rede entre os workers, então isto não é uma comparação com um cluster real de várias máquinas.
- **O host tinha CPU de sobra.** Com 32 threads, a stack inteira usou até cerca de 10 CPUs na maior parte do tempo no tamanho de 6 cores e de 15 a 18 no de 12. Em um host com menos threads, espere menos destes tamanhos.
- **Os tamanhos de 6 cores também têm o dobro da memória de executor** (6 GiB contra 3 GiB). O ganho vem dos dois, e estas execuções não permitem separá-los: mude juntas as configurações da tabela.
- **As execuções usaram o tamanho antigo de pedaço do cache** (1 MiB, o padrão do Spark), e o benchmark não foi repetido com o novo ([causa](#cache-cause)).
- **O RustFS teve limite de 2 GiB em todas as execuções das escalas 1 a 3**; o padrão é 1 GiB (`RUSTFS_MEM_LIMIT`). A memória própria dele, sem contar o cache de arquivos, chegou a 808 MiB, então os 2 GiB nunca foram o limite; estas execuções não dizem nada sobre como o padrão de 1 GiB se comporta com 6 cores (veja [Memória para o armazenamento](../configuration/environment.md#storage-memory) para isso).
- **Duas configurações de shuffle propositalmente ruins dominam os totais**: 7,0 de 20,4 minutos na escala 1 com 2 cores. Por isso a página traz as somas com e sem elas.
- **O número de arquivos acompanha o número de linhas**, não os cores, o que limita quanto as escritas podem ganhar com mais cores.
- **Os dados são sintéticos e uniformes**, fora o teste de skew, e o conjunto de testes é o do notebook: outra carga de trabalho pode se comportar de outro jeito.
