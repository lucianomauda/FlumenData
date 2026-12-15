# ADR-001: RustFS como armazenamento de objetos

| | |
|---|---|
| Status | Aceito |
| Data | 2026-12-11 |
| Tarefas | 1.2 (armazenamento), 1.9 (migração do MinIO) |

## Contexto

O FlumenData 1.x guardava o lakehouse no MinIO. Em 2026 a edição Community do MinIO foi arquivada e suas imagens foram removidas do Docker Hub, então um `docker pull` novo da stack 1.x já não funciona e não haverá mais correções. O lakehouse precisa de um armazenamento compatível com S3, com API path-style, upload multipart, rename de diretório via S3A e console web, rodando em um único container num host de 16 GB.

## Decisão

Usar o **RustFS** como armazenamento S3 da stack principal. É o que mais se aproxima de um substituto direto do MinIO: mesma API S3, console web, licença Apache-2.0, disponibilidade geral desde setembro de 2026.

A escolha veio com um go/no-go. A tarefa 1.2 precisava passar num teste S3A (escrita, leitura, upload multipart, rename de diretório) a partir de um container Spark usando a **chave de workload**, e não as credenciais root. O teste passou no cluster montado na tarefa 1.6, então o SeaweedFS, o plano B, não foi necessário.

Três regras definem como o RustFS é usado:

- **Workloads nunca recebem credenciais root.** O one-shot `storage-init` cria os buckets e um usuário e uma policy de privilégio mínimo com o CLI `rc` embutido na imagem do RustFS. Spark, Hive Metastore e os testes usam apenas a chave de workload.
- **Exposição explícita e mínima.** As origens CORS são explícitas (a imagem usa `*` por padrão), os listeners FTP, FTPS e WebDAV ficam desligados e a verificação de atualização do fabricante fica desativada.
- **Bind mount simples para os dados.** O container roda com o usuário do host e guarda os objetos em `DATA_DIR`, então os arquivos pertencem ao usuário do host e uma stack parada pode ter backup copiando o diretório.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| SeaweedFS | Mantido como plano B caso o go/no-go do S3A falhasse. Não falhou, então nunca foi necessário |
| Garage | Listado no plano como candidato e não escolhido: o RustFS oferece a API S3 e um console web como substituto quase direto do MinIO |
| Continuar no MinIO | As imagens saíram do Docker Hub, o que quebra a regra de reprodutibilidade (ADR-006), e não haverá correções |

## Consequências

Positivas:

- O endpoint S3 é um único container com cerca de 112 MiB em repouso. Sob carga, a memória cresce com os cores do Spark que leem ao mesmo tempo e com o tamanho dos dados: o primeiro limite, 512 MB, não bastou para workers de 6 cores, então desde 2026-12-15 ele é de 1 GB e configurável (`RUSTFS_MEM_LIMIT`).
- As credenciais são separadas: uma chave de workload vazada não administra o armazenamento.
- Os dados ficam em `DATA_DIR`, fora de volumes do Docker.

Negativas:

- O CLI `rc` embutido é pré-1.0, então seus comandos podem mudar entre versões. **Toda atualização de `RUSTFS_IMAGE` precisa retestar o `storage-init`** (buckets, usuário, policy).
- A imagem padrão é a variante Alpine (musl). Existe uma variante glibc caso o build musl apresente problema.
- Os dados 1.x existentes precisam ser copiados do MinIO. O [guia de atualização](../getting-started/upgrade-from-1x.md) faz isso com o rclone da imagem travada em `S3_CLI_IMAGE`.

## Implementação

- `compose/storage.yaml`: o serviço `rustfs` (filesystem raiz somente leitura, uid do host, healthcheck) e o one-shot `storage-init`.
- `.env.example` e `scripts/gen-secrets.sh`: credenciais root e de workload, geradas no `just init`.
- `scripts/check-pins.sh`: recusa origem CORS `*` e bind fora do loopback em serviços sem autenticação.
- `tests/test_01_storage.py`: leitura e escrita S3 com a chave de workload.
- `versions.env`: `RUSTFS_IMAGE`, `S3_CLI_IMAGE`. As versões e suas restrições estão na [matriz de compatibilidade](../reference/compatibility.md).

## Referências

- Repositório e documentação do RustFS: <https://github.com/rustfs/rustfs>, <https://github.com/rustfs/docs.rustfs.com>
- [Plano, seção 3 e tarefa 1.2](../roadmap/v2-plan.md)
- [Matriz de compatibilidade](../reference/compatibility.md)
