# RustFS

O RustFS é o armazenamento de objetos compatível com S3 do lakehouse: guarda os arquivos Delta e Parquet, os logs de eventos do Spark e qualquer outra coisa que você colocar num bucket. Ele substitui o MinIO, que a 1.x usava ([ADR-001](../adr/0001-rustfs-object-storage.md)). A imagem é travada por tag e digest como `RUSTFS_IMAGE` no `versions.env`; a versão está na [página de compatibilidade](../reference/compatibility.md).

## Portas e exposição

| Porta | O que é | Publicada em | Autenticação |
|---|---|---|---|
| `9000` (`RUSTFS_API_PORT`) | API S3 | `BIND_ADDRESS` | Access key e secret |
| `9001` (`RUSTFS_CONSOLE_PORT`) | Console web | `BIND_ADDRESS` | Login da conta root |

As duas portas têm autenticação nativa, então seguem o `BIND_ADDRESS` (loopback por padrão). Num servidor headless, acesse da sua estação com um túnel SSH, ou ajuste `BIND_ADDRESS` para o endereço do servidor na LAN, em rede confiável. O HTTP trafega sem criptografia: a senha root vai em claro a cada login no console e todos os dados S3 ficam sem criptografia, então um túnel SSH é o padrão mais seguro mesmo numa LAN. Com o gateway ligado (`just gateway-on`), a API S3 e o console também ficam acessíveis por TLS, em `https://<PUBLIC_HOST>:8445` e `https://<PUBLIC_HOST>:8446/rustfs/console/index.html`; o console mantém a porta própria porque tem origem própria. Veja [Acesso remoto](../getting-started/remote-access.md).

Dentro da stack, os serviços alcançam o RustFS em `http://rustfs:9000`, com acesso path-style. Ele está nas duas redes: `default` para os clientes e `cluster` para o Hive Metastore e o Spark.

## Credenciais

Há duas identidades, e elas nunca se misturam.

| Identidade | Variáveis no `.env` | Usada por | O que pode |
|---|---|---|---|
| Root | `RUSTFS_ROOT_USER`, `RUSTFS_ROOT_PASSWORD` | Você (login no console) e o one-shot `storage-init` | Tudo |
| Workload | `S3_ACCESS_KEY`, `S3_SECRET_KEY` | Spark, Hive Metastore, os testes e todo serviço futuro | Ler, gravar, apagar e fazer upload multipart de objetos, e listar os buckets de `S3_BUCKETS`, pela policy `flumen-workload`. Sem criar ou apagar buckets, sem administração |

Os workloads nunca recebem as chaves root. Para entrar no console, abra `http://localhost:9001` (troque `localhost` num host remoto) e use a conta root:

```bash
sed -n 's/^RUSTFS_ROOT_USER=//p' .env
sed -n 's/^RUSTFS_ROOT_PASSWORD=//p' .env
```

Esses comandos mostram a senha root: evite-os enquanto compartilha a tela.

Use a chave de workload em qualquer cliente S3 seu. Para a rotação, veja [Variáveis de ambiente](../configuration/environment.md).

## Buckets e storage-init

O `S3_BUCKETS` no `.env` lista os buckets, quatro por padrão:

| Bucket | Guarda |
|---|---|
| `lakehouse` | O warehouse (`s3a://lakehouse/warehouse`, onde ficam as tabelas gerenciadas e os bancos sem `LOCATION`) e qualquer tabela que você coloque ali |
| `storage` | Arquivos de uso geral |
| `spark-events` | Logs de eventos do Spark, lidos pelo History Server |
| `bench` | Dados do laboratório de benchmark (fase 4) |

O `storage-init` é um one-shot que roda a cada `just up` e é idempotente. Usando a CLI `rc` que vem na imagem do RustFS e autenticado como root, ele:

1. valida cada nome de bucket e cria os que faltam (os que já existem ficam como estão);
2. grava a policy `flumen-workload`, limitada aos buckets de `S3_BUCKETS`, substituindo qualquer versão anterior dela;
3. cria o usuário de workload se ele não existir, define o secret dele como `S3_SECRET_KEY` e anexa a policy.

Os serviços que precisam de armazenamento (Hive Metastore, Spark Connect, History Server) esperam o fim dele com `condition: service_completed_successfully`. Para adicionar um bucket, acrescente o nome em `S3_BUCKETS` e rode `just up`; remover um nome não apaga o bucket nem os dados.

## Dados em disco

Os objetos ficam em `$DATA_DIR/rustfs`, criado pelo `just init` com modo 700. O container roda como o usuário do host (`HOST_UID`, `HOST_GID`), então os arquivos são seus e não exigem `sudo` para inspecionar ou apagar. O sistema de arquivos raiz do container é somente leitura. Mantenha o `DATA_DIR` no sistema de arquivos do Linux, não em `/mnt/c` no WSL2. Para fazer backup dos objetos, pare a stack com `just down` e copie o diretório. O `just clean --data` o apaga.

## CORS e PUBLIC_HOST

O console e a API aceitam uma origem, `http://<PUBLIC_HOST>:<RUSTFS_CONSOLE_PORT>`, então o console funciona quando você o acessa pelo nome do servidor. No modo gateway o padrão também aceita `https://<PUBLIC_HOST>:<GATEWAY_CONSOLE_PORT>`, mas só enquanto `RUSTFS_CORS_ORIGINS` não estiver definida: depois que você a define, ela substitui o padrão e precisa listar toda origem que você usa. Defina `RUSTFS_CORS_ORIGINS` (separadas por vírgula, nunca `*`) para outros nomes. O `scripts/check-pins.sh` rejeita curinga e confere o valor resolvido. Os listeners de FTP, FTPS e WebDAV estão desligados, e a verificação de versão do fornecedor na inicialização está desativada.

## Saúde e dimensionamento

O healthcheck chama `/health/ready` no próprio container, o que informa a prontidão do armazenamento e do IAM, não apenas que o processo está de pé. O container tem limite de 1 GiB (`RUSTFS_MEM_LIMIT`); aumente-o quando um worker do Spark passar de 4 cores, porque um RustFS com pouca memória trava as leituras por minutos antes de o kernel matá-lo ([Memória para o armazenamento](../configuration/environment.md#storage-memory)). O orçamento completo está no [plano](../roadmap/v2-plan.md).

## Depois de trocar a imagem

O Delta 4.5 depende de o RustFS recusar uma segunda criação condicional (`If-None-Match: *`) da mesma chave. Depois de qualquer mudança em `RUSTFS_IMAGE`, rode `just test -k conditional` antes de confiar escritas à stack; veja a [emenda do ADR-003](../adr/0003-spark-delta-connect.md#emenda-2026-12-15).

## Notas para clientes S3

Use endereçamento path-style e qualquer região (`us-east-1` funciona). Um cliente que tenta criar o bucket na primeira escrita (o rclone, por exemplo) precisa ser instruído a não fazê-lo, porque a chave de workload não cria buckets: no rclone, `no_check_bucket=true`.
