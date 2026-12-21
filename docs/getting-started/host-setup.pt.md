# Preparação do host

O FlumenData roda sobre o Docker Engine com o plugin Compose e usa o [`just`](https://github.com/casey/just) como interface de linha de comando. O `scripts/bootstrap-host.sh` prepara um host Linux com as versões exatas travadas no `versions.env`, para que todo host rode o mesmo conjunto de ferramentas. Ele funciona do mesmo jeito no WSL2, no Linux instalado direto no PC e em um servidor headless na sua rede local.

## Hosts suportados e hardware mínimo

| Item | Suportado |
|---|---|
| Distribuição | Ubuntu 24.04 (noble), Ubuntu 26.04 (resolute), Debian 12 (bookworm), Debian 13 (trixie) |
| Arquitetura | x86_64 (amd64), aarch64 (arm64) |
| Sistema de init | systemd rodando como PID 1 |
| cgroups | cgroup v2 (hierarquia unificada) |
| Tipo de host | WSL2 no Windows, Linux bare-metal, servidor Linux headless na rede local |

### Memória e profiles {#memory-and-profiles}

O script mede a memória disponível para o Linux e mostra a classe dela. No WSL2, essa é a memória da VM do WSL, não a do PC inteiro (veja [WSL2](#wsl2)). O que cabe, segundo o [orçamento de memória](../roadmap/v2-plan.md#41-servicos-profiles-e-orcamento-de-memoria) do plano 2.0:

| Classe de memória | O que rodar |
|---|---|
| Abaixo de 16 GB | Não recomendado: só o core já tem limites de cerca de 12 GiB, e a máquina usou cerca de 8,9 GiB durante os smoke tests antes de o JupyterLab entrar no core (cerca de 10,5 GiB com `scale`) |
| 16 GB | O core mais um entre `orchestration`, `sql` ou `bi` (o `bi` sobe o Trino também, então inclui o `sql`); mantenha o `scale` desligado. Em 16 GB, `just test -m "not large"` cabe com o `sql` ligado (medido com a suíte completa, que é mais pesada) e com o `bi` ligado (a CI o roda num runner de 16 GB; veja a nota abaixo da tabela); por margem de segurança, rode o módulo `large` com o `sql` e o `bi` parados. Uma rodada do laboratório de engines (`just bench`) usa o core mais o `sql`, e o `orchestration` só no caminho da DAG, sem `bi` nem `scale` ([Metodologia](../benchmark/methodology.md#scenarios)) |
| 24 GB ou mais | Tudo, incluindo `bi` e `scale` (worker 2 do Spark) |

O core mais `sql` e `bi` soma cerca de 16 GiB de limites (12288 + 3072 + 1024 MiB), ou cerca de 16,1 GiB com o `caddy`. Essa soma usa o core em 12 GiB, com o JupyterLab incluído. O `just up bi` sobe o Trino também, então core + `bi` dá os mesmos 16 GiB (o one-shot `superset-init`, de 768 MiB, já terminou quando os testes rodam). O `just test` soma 2 GiB do container de testes, então core + `sql` + testes dá 17 GiB de limites e core + `bi` + testes dá 18 GiB. O uso medido é bem menor (a tabela abaixo), e core + `bi` cabe num host de 16 GB: a CI o sobe num runner de 16 GB com os limites padrão e roda o pipeline de exemplo e o `just test -m "not large"` (verde desde 2026-12-16, com no máximo 9588 dos 15983 MiB do runner em uso (amostrado) e sem swap; essa entrada pula o módulo `large` e os notebooks de exemplo). Pelos limites não sobra nada para o `orchestration` nem para o `scale`, então não adicione nenhum dos dois junto com o `bi` num host assim. O core + `orchestration` soma cerca de 13,6 GiB de limites (o core de 12 GiB mais 1,5 GiB do `airflow` e 64 MiB do `docker-socket-proxy`; o one-shot `airflow-init`, de 768 MiB, já terminou quando os testes rodam), ou 15,6 GiB com o container de testes, e o pico medido (a tabela abaixo) cabe num host de 16 GB também.

O kernel reserva parte da RAM para si, então um host de 16 GB informa cerca de 15,5 GiB; o script leva isso em conta ao escolher a classe. Os limites vêm do plano; o uso real foi medido no WSL2 (`scripts/ci/measure-memory.sh`), antes de o JupyterLab entrar no core (ele soma cerca de 0,25 GiB durante o `just test` e cerca de 0,8 GiB enquanto os notebooks de exemplo rodam):

| Stack | Em repouso (o working set da stack) | Durante o `just test` (a VM do WSL inteira) | Soma dos limites |
|---|---|---|---|
| Core (um worker Spark) | cerca de 2,2–2,5 GiB | cerca de 8,9 GiB usados pela VM do WSL: a stack cerca de 7,2 GiB mais cerca de 1,7 GiB de base da VM | 12 GiB (+ 2 GiB do container de testes enquanto ele roda) |
| Core + `scale` (dois workers) | cerca de 2,5 GiB | cerca de 10,5 GiB usados pela VM do WSL: a stack cerca de 8,7 GiB mais cerca de 1,8 GiB de base da VM | 16,5 GiB (+ 2 GiB do container de testes) |
| Core + `bi` (um worker Spark, com o Trino, JupyterLab no ar) | cerca de 4,6–5,2 GiB (4717–5334 MiB) | cerca de 12,4 GiB usados pela VM do WSL (12669 MiB, a maior amostra de três execuções completas em 2026-12-16); a soma dos picos por serviço foi de no máximo 12760 MiB, com o container de testes | 16 GiB (+ 2 GiB do container de testes) |
| Core + `orchestration` (um worker Spark, com o Airflow, JupyterLab no ar) | não medido como working set da stack; a VM inteira do WSL usou 4607 MiB em repouso | cerca de 10,5 GiB usados pela VM do WSL (10778 MiB, a maior amostra de uma execução completa em 2026-12-16, módulo `large` incluído, Airflow 3.4.0, VM de 24 GiB); sem restart e sem OOM kill | 13,6 GiB (12 GiB + 1,5 GiB do `airflow` + 64 MiB do proxy; + 2 GiB do container de testes) |

Os limites são tetos, não reservas. O Spark Connect (limite de 2,75 GiB) cresce até cerca de 80% do limite sob carga e mantém essa memória. Um worker do Spark chega a cerca de 55–70% do limite enquanto os executores rodam e volta a descer quando a alocação dinâmica os libera. O módulo `large` do `just test` o leva ao limite: um dos testes põe em cache mais dados do que o executor comporta, e o Spark grava o resto em disco. A memória de processo chega então a 89% do limite (com o swap), e a maior parte do resto é cache de arquivos, que o kernel pode tomar de volta. Dimensione o host pela coluna "Durante o `just test`", não pelo repouso. As linhas do core e do core + `scale` foram medidas antes de esse teste existir; com ele, o `just test` completo no core usou no máximo 9433 dos 15701 MiB de um runner de 16 GB da CI (amostrado), mais 553 MiB de swap (2026-12-16); em outro host, some o uso do próprio sistema operacional ao valor da stack. Números por serviço: [orçamento de memória](../roadmap/v2-plan.md#41-servicos-profiles-e-orcamento-de-memoria).

### CPU e disco

Estas são recomendações; o script não as verifica.

| Recurso | Mínimo | Recomendado |
|---|---|---|
| CPUs lógicas | 4 | 8 ou mais (para o profile `scale`) |
| Disco livre | 30 GB | 50 GB ou mais (imagens, tabelas Delta e dados TPC-H crescem rápido) |

O espaço livre que importa é o do sistema de arquivos que contém o repositório e os dados do Docker (`/var/lib/docker`). No WSL2, o `df` dentro da distro mostra o tamanho do disco virtual da distro (VHDX), não o espaço livre real: o que conta é o espaço livre na unidade do Windows onde está o VHDX.

## O que o script faz

1. **Verifica o host**: distribuição e arquitetura, o arquivo de versões, systemd como PID 1, cgroup v2 e a classe de memória, além de verificações específicas do WSL2.
2. **Instala os pré-requisitos que faltarem** a partir dos repositórios da própria distribuição: `ca-certificates`, `curl` e `gpg` (e `apparmor` quando o kernel aplica AppArmor mas as ferramentas dele não estão instaladas).
3. **Remove pacotes conflitantes da distribuição** (`docker.io`, `docker-doc`, `docker-compose`, `docker-compose-v2`, `docker-buildx`, `podman-docker`, `containerd`, `runc`), se estiverem instalados. Antes, mostra as linhas `Inst`/`Remv` de uma simulação do apt e pede confirmação. Imagens, containers e volumes em `/var/lib/docker` são mantidos.
4. **Oferece remover pacotes não usados do repositório do Docker** (`docker-ce-rootless-extras`, `docker-model-plugin`), se estiverem instalados: o FlumenData não os usa, e eles continuariam acompanhando o repositório enquanto o engine fica congelado.
5. **Adiciona o repositório apt oficial do Docker**. Baixa a chave de assinatura do Docker, confere se a única chave primária dela tem a impressão digital embutida no script e instala uma exportação mínima exatamente dessa chave em `/etc/apt/keyrings/docker.gpg`. Depois escreve `/etc/apt/sources.list.d/docker.sources`, um arquivo gerenciado pelo script.
6. **Instala os pacotes Docker travados** `docker-ce`, `docker-ce-cli`, `containerd.io`, `docker-buildx-plugin` e `docker-compose-plugin`. Para cada um, o `apt-cache madison` precisa listar exatamente uma versão no repositório do Docker que corresponda à versão travada. O script mostra a simulação do apt, instala exatamente essas versões sem pacotes recomendados (assim nada sem versão travada vem do repositório do Docker) e as congela com `apt-mark hold`.
7. **Habilita e inicia** o `docker.service`.
8. **Adiciona o seu usuário ao grupo `docker`**, o usuário que executou o `sudo`, após confirmação (veja a [nota de segurança](#nota-de-seguranca-o-grupo-docker)).
9. **Instala o `just`** a partir da release no GitHub. Baixa o arquivo compactado da sua arquitetura, verifica o checksum SHA-256 antes de extrair e instala o binário em `/usr/local/bin/just`.
10. **Exibe uma verificação**: `docker version`, `docker compose version`, `docker buildx version`, `just --version` e o driver e a versão de cgroup informados pelo `docker info`.

O script nunca executa um container, nunca baixa uma imagem e nunca altera arquivos do lado do Windows.

### O que interrompe o script

Estas condições interrompem o script **imediatamente**, mesmo com `--dry-run`:

- distribuição, release ou arquitetura não suportada (ou uma arquitetura do dpkg diferente da do kernel);
- arquivo de versões ausente, ilegível ou fora do formato exigido, ou uma variável obrigatória ausente, vazia ou malformada;
- execução sem root e sem `--dry-run`;
- ao rodar como root (também com `sudo … --dry-run`): o `/tmp` não pertence ao root ou não tem o sticky bit.

Estas interrompem uma execução real. O `--dry-run` as lista como bloqueios no final e sai com status 1:

- o systemd não é o PID 1;
- não há cgroup v2;
- outra fonte do apt aponta para `download.docker.com`;
- uma versão travada do Docker corresponde a mais de uma versão no repositório do Docker;
- a simulação do apt falha, ou removeria ou faria downgrade de um pacote que o script não gerencia;
- a simulação do apt alteraria um pacote congelado (`apt-mark hold`) que não é um dos pacotes do Docker: o script nunca passa por cima do congelamento feito por um administrador.

Estas só podem acontecer em uma execução real:

- a chave baixada não tem a impressão digital esperada;
- o `apt-get update` falha;
- uma versão travada do Docker não está no repositório do Docker para a sua release (um dry run só anota isso, porque as listas do apt do host podem ainda não incluir o repositório do Docker);
- o checksum do `just` não confere;
- as versões instaladas não são as travadas depois da instalação;
- o `docker version` falha no final;
- você recusa remover pacotes conflitantes, trocar versões instaladas do Docker ou substituir um `just` diferente;
- uma confirmação obrigatória é necessária e não há terminal nem `--yes`.

Estas só exibem avisos:

- memória abaixo da classe de 16 GB;
- repositório em `/mnt/<unidade>` no WSL2;
- integração WSL do Docker Desktop habilitada para a distro;
- chave do Docker encontrada nos keyrings legados do apt;
- outro `just` no `PATH`;
- o grupo `docker` equivaler a root;
- o Docker informar uma versão de cgroup diferente de 2, ou versões diferentes das travadas.

Recusar a inclusão do seu usuário no grupo `docker` ou a remoção dos pacotes não usados do Docker não é um erro: a etapa é pulada. Sem terminal e sem `--yes`, a remoção opcional dos pacotes não usados do Docker conta como recusada: eles são mantidos, com um aviso.

### Versões travadas e a chave do Docker

O script lê estas variáveis do `versions.env`, a fonte única de versões do projeto:

| Variável | Usada para |
|---|---|
| `DOCKER_CE_VERSION` | `docker-ce` e `docker-ce-cli` |
| `CONTAINERD_IO_VERSION` | `containerd.io` |
| `DOCKER_BUILDX_PLUGIN_VERSION` | `docker-buildx-plugin` |
| `DOCKER_COMPOSE_PLUGIN_VERSION` | `docker-compose-plugin` (a versão do Compose travada no `versions.env`) |
| `JUST_VERSION` | release do `just` |
| `JUST_SHA256_X86_64`, `JUST_SHA256_AARCH64` | SHA-256 do arquivo compactado do `just` para cada arquitetura |

As versões do Docker usam o formato `X.Y.Z-N`: a versão upstream mais a revisão Debian, sem a época (`5:`) e sem o sufixo da distribuição (`~ubuntu.24.04~noble`). Por exemplo, `X.Y.Z-N` corresponde à versão apt `5:X.Y.Z-N~ubuntu.24.04~noble`, e só a ela. O arquivo é lido como linhas simples `CHAVE=VALOR`; ele nunca é executado, e qualquer linha em outro formato interrompe o script.

A impressão digital da chave de assinatura do Docker (`9DC8 5822 9FC7 DD38 854A E2D8 8D81 803C 0EBF CD88`) **não** está no `versions.env`: ela é uma constante no script. Ela é a âncora de confiança que decide qual chave o apt aceita para o repositório do Docker, então uma atualização rotineira de versões não pode ter o poder de alterá-la. O Docker publicava essa impressão digital na documentação de instalação até 2021; o código do script cita esse registro e a data em que ela foi conferida pela última vez com a chave servida pelo Docker.

## Como executar o script

### Antes de começar

Você precisa de um usuário que possa usar `sudo`. Uma instalação mínima do Debian pode vir sem o `sudo`. Como root (`su -`):

```bash
apt-get install -y sudo
usermod -aG sudo <usuário>
```

Depois entre de novo como `<usuário>`. Instale o `git` se ele não estiver presente (`sudo apt-get install -y git`) e clone o repositório no host Linux:

```bash
git clone https://github.com/lucianomauda/FlumenData.git
cd FlumenData

# 1. Visualizar: não precisa de root, não altera nada, não usa a rede
scripts/bootstrap-host.sh --dry-run

# 2. Aplicar
sudo scripts/bootstrap-host.sh
```

### Opções

| Opção | Efeito |
|---|---|
| `--dry-run` | Mostra cada ação sem alterar nada; não precisa de root. Erros de plataforma e do arquivo de versões interrompem a visualização imediatamente; os demais problemas são listados como bloqueios no final, com status de saída 1. |
| `-y`, `--yes` | Responde sim a todas as confirmações: remover pacotes conflitantes, remover pacotes não usados do Docker, trocar versões instaladas do Docker, substituir um `just` diferente e adicionar o seu usuário ao grupo `docker`. Sem terminal (por exemplo, em automação), uma confirmação obrigatória interrompe o script, a menos que `--yes` seja usado, e a remoção opcional dos pacotes não usados do Docker é pulada. |
| `--no-docker-group` | Não adiciona nenhum usuário ao grupo `docker` e não pergunta sobre isso. |
| `--versions-file CAMINHO` | Lê outro arquivo de versões em vez do `versions.env` da raiz do repositório. |
| `-h`, `--help` | Mostra a ajuda. |

O script é idempotente: etapas que já estão no estado desejado são puladas, então você pode executá-lo de novo a qualquer momento. Se uma versão instalada for diferente da travada (por exemplo, depois de um `git pull` que altera o `versions.env`), ele mostra a versão atual e a travada e só faz a troca após a sua confirmação (ou com `--yes`).

### Depois do script

Se você foi adicionado ao grupo `docker`, inicie uma nova sessão de login (veja as notas do seu tipo de host abaixo). Depois confira com o seu usuário normal, sem `sudo`:

```bash
docker compose version
docker buildx version
just --version
docker info --format '{{.CgroupDriver}} / cgroup v{{.CgroupVersion}}'
```

## Notas por tipo de host

### WSL2

**Habilite o systemd.** O Docker roda como serviço do systemd. Dentro da distro, o `/etc/wsl.conf` precisa conter:

```ini
[boot]
systemd=true
```

Depois execute `wsl --shutdown` no Windows (PowerShell ou cmd) e reabra a distro. O comando `ps -p 1 -o comm=` deve exibir `systemd`.

**Dê memória suficiente ao WSL.** A memória e as CPUs que o Linux enxerga são definidas no lado do Windows, em `%UserProfile%\.wslconfig` (crie o arquivo se ele não existir):

```ini
[wsl2]
memory=24GB
processors=8
swap=8GB
```

- `memory`: a memória máxima da VM do WSL; é isso que a verificação de memória mede. Deixe o suficiente para o próprio Windows (por exemplo, `24GB` em um PC com 32 GB).
- `processors`: o número de CPUs lógicas entregues à VM.
- `swap`: o tamanho do arquivo de swap da VM; ajuda a absorver picos, mas é muito mais lento que a RAM.

Execute `wsl --shutdown` depois de editar o arquivo e confira dentro da distro com `free -h` e `nproc`. O script nunca edita arquivos do Windows.

**Mantenha os dados no sistema de arquivos do Linux.** Clone o repositório e mantenha todos os dados do FlumenData dentro da distro (por exemplo `~/FlumenData`), nunca em `/mnt/c` ou outro `/mnt/<unidade>`: as unidades do Windows são muito mais lentas a partir do WSL e não preservam as permissões do Linux. Pelo Windows, você ainda consegue abrir os arquivos em `\\wsl.localhost\<distro>\home\<usuário>\FlumenData`. Mantenha espaço livre suficiente na unidade do Windows onde está o disco virtual da distro (veja [CPU e disco](#cpu-e-disco)).

**Docker Desktop.** Se o Docker Desktop estiver instalado, desligue a integração WSL dele para esta distro (Docker Desktop > Settings > Resources > WSL integration), para que só o Docker Engine instalado pelo script seja usado.

**Depois da mudança no grupo `docker`**, inicie uma nova sessão: feche todos os terminais e todas as janelas do VS Code conectadas à distro, ou execute `wsl --terminate <distro>` (ou `wsl --shutdown`) no Windows, e reabra.

### Linux bare-metal

No Linux instalado direto no PC, as distribuições suportadas já usam systemd e cgroup v2, e a verificação de memória usa a RAM da máquina. Depois da mudança no grupo `docker`, saia e entre de novo na sessão (ou reinicie).

### Servidor headless na rede local

Faça tudo via SSH a partir de outro computador:

```bash
ssh <usuário>@<servidor>
git clone https://github.com/lucianomauda/FlumenData.git
cd FlumenData
scripts/bootstrap-host.sh --dry-run
sudo scripts/bootstrap-host.sh
exit   # reconecte para que o grupo docker passe a valer
```

Por padrão, o FlumenData publica as portas em `127.0.0.1`, então nada fica acessível pela rede. Vários endpoints (Spark Connect, as interfaces do Spark) não têm autenticação própria, por isso ficam na interface de loopback e chegam à rede só pelo gateway autenticado com TLS ([Acesso remoto](remote-access.md#gateway), `just gateway-on`). Sem o gateway, mantenha o padrão e acesse cada serviço por um túnel SSH a partir do seu computador:

```bash
ssh -N -L 127.0.0.1:<porta>:127.0.0.1:<porta> <usuário>@<servidor>
```

O loopback vale por host, não por usuário: qualquer conta ou processo local do servidor alcança esses endpoints, então use este arranjo apenas em um servidor cujos usuários você conhece e em quem confia.

Depois abra `http://localhost:<porta>` no seu computador. O [Acesso remoto](remote-access.md) lista as portas, o comando de túnel para a stack inteira, o gateway e as quatro variáveis que controlam a exposição.

## Nota de segurança: o grupo `docker`

Os membros do grupo `docker` controlam o daemon do Docker, que roda como root. Na prática, eles são **root no host**: podem iniciar containers privilegiados e montar qualquer diretório do host, inclusive `/`.

- O script pergunta antes de adicionar o usuário que executou o `sudo`. `--yes` aceita; `--no-docker-group` pula a etapa sem perguntar. `--dry-run` mostra o que ele decidiria.
- Se não houver um usuário do `sudo` (você executou o script a partir de um login como root ou com `su`), ninguém é adicionado; o script exibe o comando `usermod -aG docker <usuário>` a executar para o usuário pretendido.
- Sem o grupo, execute os comandos do Docker com `sudo` (por exemplo `sudo docker compose version`).
- Para remover um usuário: `sudo gpasswd -d <usuário> docker` e depois inicie uma nova sessão de login.

## Solução de problemas

### "... is not in Docker's apt repository"

A versão travada não foi encontrada pelo `apt-cache madison` para a sua distribuição e arquitetura, ou correspondeu a mais de uma entrada ("matches more than one version"). Compare as duas:

```bash
apt-cache madison docker-ce
grep -E '^(DOCKER_CE|CONTAINERD_IO|DOCKER_BUILDX_PLUGIN|DOCKER_COMPOSE_PLUGIN)_VERSION=' versions.env
```

O `X.Y.Z-N` exato precisa aparecer no `apt-cache madison` para a sua release (por exemplo `5:X.Y.Z-N~ubuntu.26.04~resolute`). O Docker às vezes publica para uma release nova de distribuição mais tarde. O `versions.env` é mantido junto com o projeto: se faltar uma versão travada para uma release suportada, abra uma issue.

### Pacotes congelados e atualizações de segurança

Os pacotes do Docker ficam congelados de propósito, então o `apt upgrade` os lista como "kept back" e não os tira das versões travadas. Veja os pacotes congelados com `apt-mark showhold`. Isso também significa que **as atualizações de segurança do Docker não chegam pelo `apt upgrade`**: elas só chegam quando o projeto atualiza o `versions.env`. Para recebê-las, atualize o repositório (`git pull`) e execute o script de novo; ele pergunta antes de trocar uma versão instalada. Evite `apt-mark unhold`: o Docker passaria a seguir o que o repositório publicar em seguida.

### "systemd is not running as PID 1"

No WSL2, habilite o systemd no `/etc/wsl.conf` como mostrado em [WSL2](#wsl2), execute `wsl --shutdown` no Windows e reabra a distro. Em containers, chroots ou sistemas com outro init, use uma instalação comum, baseada em systemd, de uma distribuição suportada.

### "cgroup v2 not found"

No WSL2, atualize o WSL com `wsl --update` no Windows e execute `wsl --shutdown`. Nos demais hosts, remova `systemd.unified_cgroup_hierarchy=0` da linha de comando do kernel (por exemplo em `/etc/default/grub`, seguido de `sudo update-grub`) e reinicie.

### "other apt sources for download.docker.com conflict"

Outra fonte do apt ainda aponta para o repositório do Docker, por exemplo um `docker.list` de uma instalação anterior. O apt recusa duas entradas com chaves diferentes ("Conflicting values set for option Signed-By"). O script para, lista cada arquivo com as linhas correspondentes e exibe o comando para corrigir. Normalmente é `sudo rm -- /etc/apt/sources.list.d/<arquivo>` quando o arquivo só lista o repositório do Docker; caso contrário, edite o arquivo e apague essas linhas. Depois execute o script de novo.

### Chave do Docker nos keyrings legados do apt

Um aviso de que a chave do Docker está em `/etc/apt/trusted.gpg` ou `/etc/apt/trusted.gpg.d/` significa que uma instalação antiga (com `apt-key`) confia nela para **todos** os repositórios, não só o do Docker. Encontre os arquivos:

```bash
for f in /etc/apt/trusted.gpg /etc/apt/trusted.gpg.d/*; do
  if [ -f "$f" ] && gpg --show-keys --with-colons "$f" 2>/dev/null | grep -q 9DC858229FC7DD38854AE2D88D81803C0EBFCD88; then echo "$f"; fi
done
```

Um arquivo em `/etc/apt/trusted.gpg.d/` que contém só a chave do Docker pode ser apagado (`sudo rm -- <arquivo>`). Do `/etc/apt/trusted.gpg` compartilhado, apague só a chave do Docker:

```bash
sudo gpg --no-default-keyring --keyring /etc/apt/trusted.gpg --batch --yes --delete-keys 9DC858229FC7DD38854AE2D88D81803C0EBFCD88
```

O gpg guarda uma cópia de segurança em `/etc/apt/trusted.gpg~`, que o apt ignora. O keyring do próprio script, `/etc/apt/keyrings/docker.gpg`, é usado só para o repositório do Docker.

### "Docker's apt key fingerprint mismatch"

A chave baixada não é a chave de assinatura do Docker. Não contorne a verificação: confirme que nada (um proxy ou inspeção de TLS) reescreve o tráfego para `download.docker.com` e tente de novo.

### "apt would also change packages this script does not manage"

A simulação do apt mostra que instalar ou remover os pacotes do Docker também removeria, faria downgrade ou alteraria outros pacotes, inclusive pacotes congelados (listados na mensagem, com as linhas `Remv`, `DOWNGRADE` e `HELD` logo acima). O script para antes de esta etapa alterar qualquer coisa. Decida você mesmo o que fazer com esses pacotes e execute o script de novo.

### "permission denied while trying to connect to the Docker daemon socket"

A sua sessão ainda não tem o grupo `docker`. Inicie uma nova sessão de login (no WSL2: feche todos os terminais e janelas do VS Code conectadas à distro, ou execute `wsl --terminate <distro>`) e confira com `id -nG`. Se você escolheu não entrar no grupo, use `sudo docker ...`.

## Próximos passos {#next-steps}

Com o host pronto, instale o FlumenData em si: siga a [Instalação](installation.md) e depois abra a sua primeira sessão no [Início Rápido](quickstart.md). Se você está migrando de uma instalação 1.x, leia antes [Atualizando da 1.x](upgrade-from-1x.md).
