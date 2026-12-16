# FlumenData

<p align="center">
  <img src="docs/assets/images/flumendata-logowithname.png" alt="FlumenData" width="360">
</p>

<p align="center"><strong>Um homelab de lakehouse no estilo Databricks: Spark, Delta Lake, catálogo Hive Metastore e armazenamento compatível com S3 sobre Docker Compose</strong></p>

<p align="center">
  <a href="https://lucianomauda.github.io/FlumenData/pt/">Documentação</a> ·
  <a href="docs/getting-started/host-setup.pt.md">Preparação do host</a> ·
  <a href="docs/getting-started/installation.pt.md">Instalação</a> ·
  <a href="./README.md">English</a>
</p>

## O que é o FlumenData?

O FlumenData roda os blocos de uma plataforma de dados gerenciada em uma máquina sob o seu controle: Spark com Delta Lake, um catálogo, armazenamento de objetos compatível com S3, notebooks, SQL e BI e, nas próximas fases, orquestração e um laboratório de benchmark de engines. Tudo é travado em versão (imagens por digest, JARs por checksum, Python por lockfile) e roda sem alterações no WSL2, no Linux bare-metal e em um servidor Linux headless na sua rede local.

## Status

**O FlumenData 2.0 está em andamento** na branch `v2`. A fase 1, o núcleo reprodutível, entrega RustFS, PostgreSQL, Hive Metastore, Spark 4.3.0 com Delta Lake 4.5.0 (master, workers, Spark Connect, History Server), smoke tests e CI. A fase 2 acrescenta JupyterLab com notebooks de exemplo (também usável pelo VS Code), Spark Declarative Pipelines, Trino (`just up sql`) e Superset (`just up bi`). Airflow, o laboratório de benchmark e o gateway autenticado chegam nas próximas fases; veja o [plano](docs/roadmap/v2-plan.pt.md). Vindo da 1.x? Leia [Atualizando da 1.x](docs/getting-started/upgrade-from-1x.pt.md).

## Requisitos

- Um host Linux: WSL2, Linux bare-metal ou servidor headless (Ubuntu 24.04 ou 26.04, Debian 12 ou 13).
- 16 GB de RAM para o conjunto de profiles padrão, e 30 GB de disco livre.
- Docker Engine, Compose, Buildx e `just`: o [`scripts/bootstrap-host.sh`](docs/getting-started/host-setup.pt.md) os instala nas versões travadas.

## Início rápido

```bash
git clone --branch v2 https://github.com/lucianomauda/FlumenData.git
cd FlumenData
just init   # .env com segredos aleatórios e o diretório de dados
just up     # constrói as imagens, sobe a stack e espera até ficar saudável
just test   # smoke tests contra a stack em execução
```

Depois siga o [Início Rápido](docs/getting-started/quickstart.pt.md) para criar a sua primeira tabela Delta.

## Documentação

A documentação da 2.0 está publicada em <https://lucianomauda.github.io/FlumenData/pt/>, em português e inglês. As principais páginas, que também podem ser lidas aqui no repositório:

- [Preparação do host](docs/getting-started/host-setup.pt.md)
- [Instalação](docs/getting-started/installation.pt.md)
- [Início Rápido](docs/getting-started/quickstart.pt.md)
- [Arquitetura](docs/getting-started/architecture.pt.md)
- [Acesso remoto](docs/getting-started/remote-access.pt.md)
- [JupyterLab](docs/services/jupyterlab.pt.md), [Trino](docs/services/trino.pt.md) e [Superset](docs/services/superset.pt.md)
- [Comandos](docs/configuration/commands.pt.md)
- [Limitações conhecidas](docs/reference/known-limitations.pt.md)

## Licença

Este projeto é licenciado sob a Licença MIT; veja o arquivo [LICENSE](LICENSE).
