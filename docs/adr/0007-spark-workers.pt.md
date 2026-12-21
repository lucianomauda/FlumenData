# ADR-007: Dois workers Spark, o segundo desligado por padrão

| | |
|---|---|
| Status | Aceito |
| Data | 2026-12-11 (números remedidos em 2026-12-13, tarefa 1.7) |
| Tarefas | 1.6 (cluster), 1.7 (medições) |

## Contexto

A stack precisa mostrar paralelismo no Spark, o que exige pelo menos dois workers, e também precisa caber num host de 16 GB (princípio P6: todo serviço tem limite de memória e o conjunto de profiles padrão cabe em 16 GB). O host de desenvolvimento é uma VM WSL2 que tinha 16 GB quando o plano foi escrito e hoje tem cerca de 24 GB. Muitos usuários terão 16 GB. Dois workers de 4 GB sempre ligados não deixam espaço para o resto do core num host assim.

## Decisão

1. **Dois workers da classe de 4 GB, com o `spark-worker-2` atrás do profile `scale`.** O core padrão tem um worker. `just scale-on` e `just scale-off` ligam e desligam o segundo; `just up scale` o sobe junto com o resto. Os dois workers usam a mesma definição de serviço.
2. **Um executor por worker, dimensionado por um único par de variáveis.** Um worker oferece exatamente `SPARK_EXECUTOR_MEMORY` aos executors, então sempre hospeda um executor, e roda dentro do limite de container `SPARK_WORKER_MEM_LIMIT`. O `SPARK_WORKER_MEMORY` deixou de existir. `SPARK_WORKER_CORES` define os cores (padrão 2).
3. **A regra de dimensionamento.** `SPARK_WORKER_MEM_LIMIT` é cerca de `SPARK_EXECUTOR_MEMORY` mais 1,5 GB. O extra cobre a JVM do daemon do worker (heap de 256 MB mais off-heap limitado), a memória off-heap limitada do executor e os workers Python; o modo standalone não contabiliza `memoryOverhead`. Os pares do `.env.example`:

    | `SPARK_EXECUTOR_MEMORY` | `SPARK_WORKER_MEM_LIMIT` | |
    |---|---|---|
    | `2g` | `3584m` | host pequeno |
    | `3g` | `4608m` | padrão |
    | `6g` | `7680m` | host grande |

4. **Toda outra JVM é limitada do mesmo jeito**: heap mais metaspace, code cache e memória direct limitados cabem no limite do container por construção, e `MALLOC_ARENA_MAX=2` é definido em todo papel JVM (veja abaixo).
5. **O orçamento é medido, não estimado.** O `scripts/ci/measure-memory.sh` amostra o `docker stats`, os restarts e os OOM kills durante o `just test`, e sinaliza qualquer serviço em 90% ou mais do seu limite. Os números da [seção 4.1 do plano](../roadmap/v2-plan.md) vêm dele.

### O que as medições mostraram

- Os limites do core da fase 1 somam cerca de 10,5 GiB (11,5 GiB com o JupyterLab, a partir da tarefa 2.1, e 12 GiB desde que o limite do RustFS passou de 512 MiB para 1 GiB, em 2026-12-15). O uso medido é de cerca de 2,2 a 2,5 GiB em repouso e de cerca de 7,1 GiB de picos por serviço durante o `just test`.
- Um worker chega a cerca de 54 a 70% do seu limite nos testes; com `scale`, os dois workers dividem as tarefas. Atualização de 2026-12-16: o teste de spill adicionado ao módulo `large` em 2026-12-15 leva o worker ao limite; a memória de processo chega a 89% dele (com o swap), e a maior parte do resto é cache de páginas (plano, seção 4.1).
- O `spark-connect` era o mais apertado nas execuções da tarefa 1.7 (cerca de 77 a 81% do limite de 2,75 GiB); em 2026-12-16 o worker (acima) e o History Server (91%) chegaram mais perto dos deles. Sua memória anônima crescia de uma execução de testes para a seguinte porque a glibc cria oito arenas de malloc por core de CPU; o `MALLOC_ARENA_MAX=2` em todo papel JVM (um template `jvm` compartilhado) a mantém estável. O limite foi aumentado apenas para acompanhar o pico medido.
- O master e os daemons dos workers rodam com metaspace, code cache e memória direct limitados, `ExitOnOutOfMemoryError` e `-XX:ActiveProcessorCount=2`, então seu consumo deixou de crescer com a quantidade de CPUs do host.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Dois workers sempre ligados | Não cabe o core mais Jupyter, Trino ou Airflow num host de 16 GB |
| Apenas um worker | A stack não conseguiria mostrar execução distribuída |
| Um `SPARK_WORKER_MEMORY` separado ao lado da memória do executor | Duas variáveis que precisam concordar podem discordar; oferecer exatamente a memória de um executor dentro do limite do container elimina a segunda |
| Aumentar todos os limites por segurança | Limites são tetos e a soma precisa caber no host; os números medidos mostram onde falta folga |

## Consequências

Positivas:

- O padrão cabe num host de 16 GB, e o `scale` mostra paralelismo quando há memória (cerca de 10,5 GiB usados pela máquina inteira durante o `just test` na VM de 24 GB, contando os 1,7 a 1,8 GiB da própria VM).
- O usuário redimensiona o cluster editando duas variáveis no `.env`.
- O sinal de 90% do `measure-memory.sh` torna visível um serviço apertado antes que ele seja morto.

Negativas:

- Com um worker não há paralelismo entre workers; os shuffles usam os cores de um executor.
- A alocação dinâmica começa com zero executors, então a primeira consulta depois de ociosidade espera um subir.
- A regra de dimensionamento é empírica. Outro Spark ou outra carga pode pedir outra margem, e os números foram medidos em um host (WSL2, 24 GiB, 32 CPUs).
- O `just test` acrescenta um container de 2 GB. Num host de 16 GB, pare os profiles opcionais antes de rodar a suíte completa; o `just test -m "not large"` cabe com o `sql` ou o `bi` ligado.
- Num host de 16 GB só cabem com folga o core mais um entre `orchestration` ou `sql`; `sql` e `bi` juntos não deixam folga. Atualização de 2026-12-16: core + `bi` (Trino e Superset) passa nos smoke tests da CI (sem o módulo `large`) num runner de 16 GB com os limites padrão, então cabe, sem `orchestration` nem `scale` junto.

## Implementação

- `compose/spark.yaml`: `spark-worker-1`, `spark-worker-2` (`profiles: [scale]`), `mem_limit: ${SPARK_WORKER_MEM_LIMIT:-4608m}`, os limites dos daemons (`x-spark-daemon`).
- `compose/_common.yaml`: o template `jvm` com `MALLOC_ARENA_MAX`.
- `.env.example`: `SPARK_EXECUTOR_MEMORY`, `SPARK_WORKER_MEM_LIMIT`, `SPARK_WORKER_CORES`; o `scripts/ci/size-for-ci.sh` reduz os executors para um runner hospedado.
- `justfile`: `scale-on`, `scale-off`.
- `scripts/ci/measure-memory.sh`: a ferramenta de medição. As classes de host e a tabela de memória estão em [Preparação do host](../getting-started/host-setup.md).

## Referências

- Spark standalone: <https://spark.apache.org/docs/latest/spark-standalone.html>
- Alocação dinâmica de recursos do Spark: <https://spark.apache.org/docs/latest/job-scheduling.html#dynamic-resource-allocation>
- Parâmetros de malloc da glibc (`MALLOC_ARENA_MAX`): <https://www.gnu.org/software/libc/manual/html_node/Memory-Allocation-Tunables.html>
- [Plano, seção 4.1, orçamento de memória e uso medido](../roadmap/v2-plan.md)
