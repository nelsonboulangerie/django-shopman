"""Instalação do agente do balcão — o que a tela do Admin mostra.

O dono já está no Admin configurando o terminal; obrigá-lo a sair dali para
caçar um arquivo no repositório é atrito bobo. Esta projection monta o que a
página precisa: o comando **já preenchido** com o token, a fila e a origem
daquele balcão, e o estado de cada pré-requisito.

O token vive aqui de propósito. Ele não abre nada além da gaveta daquele
terminal, e a alternativa — transcrever 43 caracteres de um terminal Linux para
o formulário — errava calada e só aparecia como 401 na hora de dar troco.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from django.conf import settings

#: Onde o agente mora na árvore do deploy. O Dockerfile copia `tools/` só por
#: causa desta tela — se o download quebrar em produção e funcionar local, é
#: aqui que se olha primeiro.
AGENT_SOURCE = Path(settings.BASE_DIR) / "tools" / "pos-counter-agent" / "counter_agent.py"

AGENT_FILENAME = "counter_agent.py"

#: O instalador de dois cliques do Windows (DEV-2026-1532). Leva dentro o
#: agente e o MESMO comando que a página mostra: os dois nunca divergem.
INSTALLER_FILENAME = "instalar-agente-do-balcao.cmd"

#: Linux é o SO **oficial** do balcão — é para onde a máquina do caixa vai. Os
#: outros dois existem por uma razão concreta, não por completude: o caixa ainda
#: roda Windows e a troca não dá para ser feita com a loja aberta, e o dono
#: precisa conseguir testar do Mac dele.
OS_CHOICES = (
    ("linux", "Linux", "o oficial"),
    ("windows", "Windows", "o caixa hoje"),
    ("macos", "macOS", "para testar"),
)
DEFAULT_OS = "linux"


def normalize_os(value: str) -> str:
    value = str(value or "").strip().lower()
    return value if value in {key for key, _, _ in OS_CHOICES} else DEFAULT_OS


@dataclass(frozen=True)
class AgentStep:
    """Um passo da instalação, com o comando pronto quando houver um."""

    title: str
    detail: str
    command: str = ""


@dataclass(frozen=True)
class OSOption:
    key: str
    label: str
    note: str
    active: bool
    url: str


@dataclass(frozen=True)
class AgentInstallGuide:
    terminal_ref: str
    terminal_label: str
    adapter: str
    configured: bool
    #: Por que este terminal ainda não está pronto, em uma frase. Vazio = pronto.
    blocker: str
    #: O arquivo existe nesta instalação? `False` = não veio na imagem.
    source_available: bool
    source_bytes: int
    #: Carimbo do arquivo que ESTA instalação entrega. O balcão só se atualiza
    #: pelo download daqui, e sem carimbo ninguém sabe se a máquina está com o
    #: atual — "reinstalei e continua igual" vira meia hora perdida.
    source_build: str
    download_url: str
    os_key: str = DEFAULT_OS
    os_label: str = "Linux"
    #: Aviso quando o SO escolhido não é o oficial. Vazio no Linux.
    os_caveat: str = ""
    os_options: tuple[OSOption, ...] = field(default_factory=tuple)
    steps: tuple[AgentStep, ...] = field(default_factory=tuple)
    #: Os comandos do dia a dia, prontos para copiar. Separados dos `steps`
    #: porque instalação se faz uma vez e diagnóstico se faz sempre — misturar
    #: obrigaria a reler o roteiro inteiro para achar o comando de conferir.
    commands: tuple[AgentStep, ...] = field(default_factory=tuple)
    #: O comando de instalação deste terminal, o mesmo do passo "Rode o
    #: instalador". O instalador do Windows é escrito a partir dele.
    install_command: str = ""
    #: Estado do relay visto pelo servidor. O segredo nunca volta: uma
    #: credencial emitida só pode ser substituída por outra.
    relay_active: bool = False
    relay_ready: bool = False
    #: Pareada e nunca se apresentou: o passo "Rode o instalador" vira o botão do comando completo.
    relay_never_seen: bool = False
    relay_status_label: str = "Não pareado"
    relay_status_detail: str = ""
    relay_credential_ref: str = ""
    relay_credential_version: str = ""
    relay_can_issue: bool = False
    relay_blocker: str = ""
    #: O instalador sai sem o código de ligação? "" quando leva (ou já leva);
    #: `sem_permissao` ou `relay_indisponivel` quando não. Fato único: a página,
    #: o POST que monta o arquivo e o `.cmd` leem este campo (#5739).
    code_gap: str = ""
    #: O que falta e quem resolve, na frase da tela. Vazio quando `code_gap` é.
    code_gap_why: str = ""
    #: Existe somente na resposta POST que acabou de gerar o código (ou, na
    #: impressora de estação, o bearer). Não é persistido, não entra em URL e
    #: não reaparece no GET.
    relay_install_command: str = ""
    relay_secret_once: str = ""
    #: Até quando o código de uma vez do comando vale ("14h32"). Só no POST.
    relay_pairing_expires_label: str = ""
    #: O último código gerado, em uma frase: quem, quando e o que aconteceu com ele.
    relay_last_pairing: str = ""
    #: O terminal é a impressora de uma estação do KDS sem tela (a Via
    #: Cozinha). Ela não tem agente próprio: entra como ``extra_printers`` no
    #: agente do PC do balcão (PR #1166). O ``--install`` desta página, rodado
    #: lá, TROCARIA o token e a credencial do relay do balcão pelos desta
    #: impressora — o PDV passaria a levar 401 e a gaveta pararia de abrir. Por
    #: isso, aqui, a página mostra o trecho do ``agent.json`` em vez do comando.
    extra_printer: bool = False
    #: As estações que imprimem aqui ("Lanches"), para a página dizer de quem é.
    extra_printer_stations: str = ""
    #: O trecho ``extra_printers`` pronto para colar — com o segredo só na
    #: resposta que acabou de emitir a credencial.
    extra_printer_snippet: str = ""


def build_agent_install(
    terminal,
    *,
    download_url: str,
    os_key: str = DEFAULT_OS,
    relay_bearer: str = "",
    pairing_code: str = "",
    pairing_expires_at=None,
    pairing_allowed: bool = True,
) -> AgentInstallGuide:
    from shopman.backstage.services.pos_hardware import DeviceAgentConfig

    config = DeviceAgentConfig.from_terminal(terminal)
    available = AGENT_SOURCE.is_file()
    os_key = normalize_os(os_key)
    relay = _relay_state(terminal)
    relay_server_url = _relay_server_url()

    relay_blocker = ""
    if not config.available:
        relay_blocker = "Configure primeiro o agente local deste terminal."
    else:
        from shopman.backstage.services.print_jobs import PrinterConfig

        printer = PrinterConfig.from_terminal(terminal)
        if not printer.accepts_preparation:
            relay_blocker = printer.problem or "Ative a impressora de preparação neste terminal."
        elif not relay_server_url:
            relay_blocker = "O endereço HTTPS da API de operadores não está configurado."

    blocker = ""
    if not config.declared:
        blocker = "Ative a impressora de preparação ou a gaveta pelo agente local e salve o terminal."
    elif config.misconfigured_reason:
        blocker = config.misconfigured_reason
    elif not available:
        # Falha honesta em vez de um download que devolve 500 no balcão.
        blocker = "O arquivo do agente não veio nesta instalação. Confira o COPY tools do Dockerfile."

    # Nunca deixar um chamador acidentalmente montar um comando incompleto com
    # bearer. A view valida antes de emitir, mas a projection também é uma
    # fronteira de segurança e deve falhar fechada por conta própria.
    stations = _kitchen_stations_printing_to(terminal)
    extra_printer = bool(stations)
    relay_open = not relay_blocker and not blocker
    # O bearer só aparece no trecho da impressora de estação; o balcão recebe
    # o código de uma vez, que o instalador troca pela credencial.
    effective_relay_bearer = relay_bearer if relay_open and extra_printer else ""
    effective_pairing_code = pairing_code if relay_open and not extra_printer else ""
    label = next(lbl for key, lbl, _ in OS_CHOICES if key == os_key)
    snippet = ""
    if extra_printer:
        snippet = extra_printer_snippet(terminal, relay_bearer=effective_relay_bearer)
        steps = _extra_printer_steps(terminal, os_key, snippet=snippet) if not blocker else ()
        install_command = snippet if effective_relay_bearer else ""
    else:
        steps = (
            _steps(
                config,
                os_key,
                relay_server_url=relay_server_url,
                station_ref=terminal.ref,
                terminal_label=terminal.label or terminal.ref,
                pairing_code=effective_pairing_code,
            )
            if not blocker
            else ()
        )
        install_command = next((step.command for step in steps if "--install" in step.command), "")
    can_issue = not relay_blocker and not blocker
    code_gap, code_gap_why = "", ""
    if not (relay_bearer or pairing_code):
        if not pairing_allowed:
            code_gap, code_gap_why = "sem_permissao", "Para o instalador completo, peça a quem gerencia os operadores."
        elif not can_issue:
            code_gap = "relay_indisponivel"
            code_gap_why = f"Antes, resolva no terminal: {relay_blocker or blocker}"
    return AgentInstallGuide(
        terminal_ref=terminal.ref,
        terminal_label=terminal.label or terminal.ref,
        adapter="agent" if config.declared else "",
        configured=config.available,
        blocker=blocker,
        source_available=available,
        source_bytes=AGENT_SOURCE.stat().st_size if available else 0,
        source_build=agent_source_build(),
        download_url=download_url,
        os_key=os_key,
        os_label=label,
        os_caveat=_OS_CAVEATS.get(os_key, ""),
        os_options=tuple(
            OSOption(key=key, label=lbl, note=note, active=key == os_key, url=f"?so={key}")
            for key, lbl, note in OS_CHOICES
        ),
        steps=steps,
        # Os comandos do dia a dia saem MESMO com blocker: quando o terminal
        # está mal configurado é justamente quando alguém precisa rodar o
        # `--doctor` para descobrir o que falta.
        commands=_commands(os_key),
        install_command="" if extra_printer else install_command,
        relay_active=relay["active"],
        relay_ready=relay["ready"],
        relay_never_seen=relay["never_seen"],
        relay_status_label=relay["label"],
        relay_status_detail=relay["detail"],
        relay_credential_ref=relay["credential_ref"],
        relay_credential_version=relay["credential_version"],
        relay_can_issue=can_issue,
        relay_blocker=relay_blocker,
        code_gap=code_gap,
        code_gap_why=code_gap_why,
        relay_install_command=install_command if (effective_relay_bearer or effective_pairing_code) else "",
        relay_secret_once=effective_relay_bearer,
        relay_pairing_expires_label=(
            _clock(pairing_expires_at) if effective_pairing_code and pairing_expires_at else ""
        ),
        relay_last_pairing=_last_pairing(terminal),
        extra_printer=extra_printer,
        extra_printer_stations=", ".join(stations),
        extra_printer_snippet=snippet,
    )


#: O que o trecho mostra no lugar do segredo antes de ele ser emitido.
SECRET_PLACEHOLDER = "SEGREDO-GERADO-NESTA-PÁGINA"


def _kitchen_stations_printing_to(terminal) -> list[str]:
    """As estações do KDS que imprimem a Via Cozinha neste terminal."""
    from shopman.backstage.models import KDSInstance

    return list(KDSInstance.objects.filter(print_terminal=terminal).order_by("name").values_list("name", flat=True))


def extra_printer_snippet(terminal, *, relay_bearer: str = "") -> str:
    """O item de ``extra_printers`` desta impressora, pronto para colar no ``agent.json``.

    ``queue`` sugere o ``ref`` do terminal — é o nome que o passo anterior manda
    dar à fila no sistema, para os dois baterem sem ninguém transcrever nada.
    ``server_url`` e ``agent_id`` ficam de fora: o agente herda os do balcão.
    """
    import json

    item = {
        "ref": terminal.ref,
        "queue": terminal.ref,
        "station_ref": terminal.ref,
        "relay_token": relay_bearer or SECRET_PLACEHOLDER,
    }
    body = json.dumps(item, ensure_ascii=False, indent=2)
    indented = "\n".join(f"    {line}" for line in body.splitlines())
    return f'"extra_printers": [\n{indented}\n]'


def _extra_printer_steps(terminal, os_key: str, *, snippet: str) -> tuple[AgentStep, ...]:
    """Os passos da impressora de estação: fila no PC do balcão, trecho no agent.json, reiniciar."""
    runtime = _OS_RUNTIME[os_key]
    queue = terminal.ref
    if os_key == "windows":
        queue_step = AgentStep(
            title="Cadastre a impressora no PC do balcão",
            detail=(
                "Configurações → Impressoras e scanners → Adicionar dispositivo → “A impressora que eu quero "
                "não está na lista” → endereço TCP/IP. Use o IP da impressora (fixe esse IP no roteador), "
                f"porta 9100, driver “Generic / Text Only”, e dê a ela o nome {queue}: esse nome é a fila."
            ),
        )
    else:
        queue_step = AgentStep(
            title="Cadastre a impressora no PC do balcão",
            detail=(
                "A impressora entra como fila do sistema, com o mesmo nome deste terminal. Troque o IP pelo "
                "da impressora (e fixe esse IP no roteador). A segunda linha deve responder “accepting requests”."
            ),
            command=f"sudo lpadmin -p {queue} -E -v socket://IP_DA_IMPRESSORA:9100 -m raw\nlpstat -a {queue}",
        )
    restart = {
        "linux": "systemctl --user restart nelson-pos-counter",
        "macos": "launchctl kickstart -k gui/$(id -u)/com.nelson.pos-counter",
        "windows": 'schtasks /end /tn "NelsonPosCounter" & schtasks /run /tn "NelsonPosCounter"',
    }[os_key]
    config_file = {
        "linux": "~/.config/nelson-pos-counter/agent.json",
        "macos": "~/.config/nelson-pos-counter/agent.json",
        "windows": "%LOCALAPPDATA%\\NelsonPosCounter\\agent.json",
    }[os_key]
    agente = f"{runtime['python']} {runtime['installed']}"
    return (
        queue_step,
        AgentStep(
            title="Acrescente esta impressora ao agente do balcão",
            detail=(
                f"Esta impressora não tem agente próprio: quem busca o papel dela é o agente que já roda no PC "
                f"do balcão. Abra {config_file} e acrescente o trecho abaixo, sem mexer no resto (uma vírgula "
                "depois do item anterior). Não rode o instalador desta página no balcão: ele trocaria o token e a "
                "credencial do balcão pelos desta impressora, e o PDV pararia de abrir a gaveta. "
                "O segredo sai no botão “Ativar impressão por tablets”, uma vez só."
            ),
            command=snippet,
        ),
        AgentStep(
            title="Confira e reinicie o agente",
            detail=(
                "O relatório aponta o item errado sem derrubar o balcão. Depois de reiniciar, esta página deve "
                "mostrar “Relay conectado”, e a estação do KDS, “Pronta”."
            ),
            command=f"{agente} --doctor\n{restart}",
        ),
    )


def _clock(moment) -> str:
    from shopman.utils.formatting import format_local

    return format_local(moment, "{clock}")


def _last_pairing(terminal) -> str:
    """O último código do comando completo, para quem olha a página entender o que houve."""
    from django.utils import timezone

    from shopman.backstage.models import PrintAgentPairing

    pairing = PrintAgentPairing.objects.filter(terminal=terminal).select_related("created_by").first()
    if pairing is None:
        return ""
    who = pairing.created_by.get_username() if pairing.created_by else "alguém"
    from shopman.utils.formatting import format_local

    made = f"Último comando gerado por {who} em {format_local(pairing.created_at, '%d/%m às {clock}')}"
    if pairing.used_at:
        return f"{made}, rodado no balcão às {_clock(pairing.used_at)}."
    if pairing.revoked_at:
        return f"{made}, substituído por um mais novo sem ser rodado."
    if timezone.now() >= pairing.expires_at:
        return f"{made}, venceu às {_clock(pairing.expires_at)} sem ser rodado. Gere outro."
    return f"{made}, vale até {_clock(pairing.expires_at)}."


def _relay_server_url() -> str:
    """URL canônica que o agente usa sem depender do host aberto no Admin."""
    from urllib.parse import urlsplit

    configured = str(getattr(settings, "SHOPMAN_OPERATOR_API_HOST", "") or "").strip()
    if not configured:
        return ""
    candidate = configured if "://" in configured else f"https://{configured}"
    parsed = urlsplit(candidate)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        return ""
    return f"https://{parsed.netloc}"


def _relay_state(terminal) -> dict[str, object]:
    """Resumo não sensível da credencial; nunca tenta reconstruir o bearer."""
    from shopman.utils.formatting import format_local

    from shopman.backstage.models import PrintAgentCredential
    from shopman.backstage.services.print_jobs import relay_presence

    credential = (
        PrintAgentCredential.objects.filter(terminal=terminal, is_active=True).order_by("-last_seen_at", "-pk").first()
    )
    if credential is None:
        return {
            "active": False,
            "ready": False,
            "never_seen": False,
            "label": "Não pareado",
            "detail": "Gere um comando completo para a estação buscar impressões enviadas por tablets.",
            "credential_ref": "",
            "credential_version": "",
        }
    presence = relay_presence(credential)
    label, detail = {
        "ready": ("Relay conectado", "A estação está buscando trabalhos e pode receber impressões de outros dispositivos."),
        "pending": ("Aguardando o agente", "Rode no computador do balcão o comando completo que acabou de ser gerado."),
        "never": (
            "Nunca se apresentou",
            f"Pareado em {format_local(credential.rotated_at, '%d/%m/%Y')}, mas o comando completo não foi rodado "
            "no computador do balcão. Gere o comando completo abaixo e rode-o lá.",
        ),
        "stale": (
            "Parou de se apresentar",
            f"Visto por último em {format_local(credential.last_seen_at, '%d/%m às {clock}')}. "
            "Confira se o computador do balcão está ligado e com internet.",
        ),
    }[presence]
    return {
        "active": True,
        "ready": presence == "ready",
        "never_seen": presence == "never",
        "label": label,
        "detail": detail,
        "credential_ref": str(credential.ref),
        "credential_version": f"{credential.ref}:{credential.rotated_at.isoformat()}",
    }


_OS_CAVEATS = {
    "windows": (
        "O balcão vai virar Linux, que é o sistema oficial. O Windows existe porque a "
        "máquina do caixa ainda roda Windows e a troca não pode ser feita com a loja aberta; "
        "aqui o agente entrega os bytes pelo spooler do próprio Windows."
    ),
    "macos": (
        "Caminho de teste, não o do balcão. Funciona igual ao Linux (mesmo comando de "
        "impressão), mas quem vai atender o caixa é a máquina Linux."
    ),
}

#: Só duas coisas mudam de verdade entre os sistemas: o nome do interpretador e
#: onde o agente deixa o registro das aberturas. O comando de instalação e o
#: mecanismo de envio são os mesmos no Linux e no macOS (ambos CUPS); o Windows
#: troca o mecanismo por baixo, mas não a linha que a pessoa digita.
#: Onde o agente FICA depois de instalado. Os comandos do dia a dia apontam
#: para cá, não para a pasta de downloads: o arquivo baixado é descartável — o
#: instalador se copia sozinho — e mandar o dono rodar `--doctor` no Downloads
#: faz ele diagnosticar uma cópia que não é a que está no ar.
_OS_RUNTIME = {
    "linux": {
        "installed": "~/.local/share/nelson-pos-counter/counter_agent.py",
        "python": "python3",
        "logs": "journalctl --user -u nelson-pos-counter -f",
        "logs_note": "O agente registra cada abertura e cada impressão no journal do sistema.",
        "carry": "Pendrive, scp, ou copiar e colar num editor, o que for mais fácil.",
    },
    "macos": {
        "installed": "~/.local/share/nelson-pos-counter/counter_agent.py",
        "python": "python3",
        "logs": "tail -f ~/.local/share/nelson-pos-counter/counter-agent.log",
        "logs_note": "No macOS o launchd não guarda a saída, então o agente escreve num arquivo.",
        "carry": "Pendrive, AirDrop, ou copiar e colar num editor.",
    },
    "windows": {
        "installed": "%LOCALAPPDATA%\\NelsonPosCounter\\counter_agent.py",
        "python": "python",
        "logs": "type %LOCALAPPDATA%\\NelsonPosCounter\\counter-agent.log",
        "logs_note": "No Windows o agente roda sem janela de console, então escreve num arquivo.",
        "carry": "Pendrive ou copiar e colar num editor (Bloco de Notas serve).",
    },
}


def _commands(os_key: str) -> tuple[AgentStep, ...]:
    """Todo comando que o balcão pode precisar, pronto para copiar.

    Existe porque a alternativa é o dono transcrever comando de uma conversa
    para o terminal — e cada transcrição é uma chance de errar um caractere e
    concluir que o defeito é da impressora. Nenhum comando desta casa deveria
    morar fora da tela onde ele é usado.
    """
    runtime = _OS_RUNTIME[os_key]
    agente = f"{runtime['python']} {runtime['installed']}"
    return (
        AgentStep(
            title="Está tudo certo neste balcão?",
            detail=(
                "Um relatório: a versão instalada contra a que está no ar, a config, o "
                "serviço, o serviço antigo e a impressora. Não para no primeiro problema: "
                "varre tudo e diz o que fazer em cada linha."
            ),
            command=f"{agente} --doctor",
        ),
        AgentStep(
            title="A gaveta abre?",
            detail="Manda os cinco bytes direto, sem passar pelo navegador. Se abrir aqui e não abrir no PDV, o problema é de rede ou token, não da impressora.",
            command=f"{agente} --kick",
        ),
        AgentStep(
            title="A impressora está boa?",
            detail="Sai uma página com acento, régua de largura e QR. É o papel que responde, não o palpite.",
            command=f"{agente} --test-print",
        ),
        AgentStep(
            title="Dá para saber se a gaveta ficou aberta?",
            detail=(
                "Ele conduz o teste: pede a gaveta fechada, lê; pede aberta, lê de novo; e "
                "compara. Se der certo, o sistema pode passar a avisar quando alguém deixa a "
                "gaveta aberta. Se não der, ele diz que por este caminho não dá."
            ),
            command=f"{agente} --drawer-status",
        ),
        AgentStep(
            title="O que o agente registrou",
            detail=f"{runtime['logs_note']} É a verdade física do balcão.",
            command=runtime["logs"],
        ),
    )


def _steps(
    config,
    os_key: str,
    *,
    relay_server_url: str = "",
    station_ref: str = "",
    terminal_label: str = "",
    pairing_code: str = "",
) -> tuple[AgentStep, ...]:
    runtime = _OS_RUNTIME[os_key]
    origins = operator_origins()
    # Com o código de pareamento, o token da gaveta chega na troca do código (#5702): o
    # comando e o instalador de dois cliques não o levam.
    install = f"{runtime['python']} {AGENT_FILENAME} --install"
    if not pairing_code:
        install += f" --token {config.token}"
    for origin in origins:
        install += f" --origin {origin}"
    if pairing_code:
        # O nome vai no comando para o instalador, se a reserva falhar, dizer o
        # caminho do Admin com o nome que a pessoa vê na lista.
        safe_label = re.sub(r"[^\w .()-]", "", terminal_label).strip() or station_ref
        install += (
            f" --server-url {relay_server_url} --station {station_ref}"
            f' --terminal "{safe_label}" --pair {pairing_code}'
        )

    prereq = (
        "Precisa do Python instalado. O Windows não traz de fábrica: se o comando não for "
        "reconhecido, instale pela Microsoft Store (procure por Python) e tente de novo."
        if os_key == "windows"
        else "O Python já vem instalado neste sistema."
    )
    # O botão de copiar não basta: o comando só roda colado no Prompt de
    # Comando, na pasta onde o arquivo foi salvo (DEV-2026-1532).
    where = (
        "Abra o Prompt de Comando (tecla Windows, digite cmd e tecle Enter), entre na pasta do "
        "arquivo com cd %USERPROFILE%\\Downloads, cole o comando com o botão direito do mouse e "
        "tecle Enter. "
        if os_key == "windows"
        else ""
    )

    return (
        AgentStep(
            title="Leve o arquivo até a máquina",
            detail=(
                f"É um arquivo só, sem instalar mais nada junto. {runtime['carry']} Ele não "
                "precisa ficar em lugar nenhum especial: o instalador se copia sozinho para "
                "o lugar certo."
            ),
        ),
        AgentStep(
            title="Rode o instalador",
            detail=(
                where + "Ele lista as impressoras e pergunta qual é a térmica. Ela já existe, é por "
                "ela que o recibo sai hoje. "
                + ("O token chega com o código" if pairing_code else "O token já vai no comando")
                + ", então não há nada para copiar de volta para cá. "
                + (
                    "Este comando também liga a reserva: depois dele, um tablet pode mandar a etiqueta para esta estação. "
                    "O código dentro dele vale 10 minutos e uma vez só; se passar, gere outro nesta página. "
                    if pairing_code
                    else ""
                )
                + prereq
            ),
            command=install,
        ),
        AgentStep(
            title="Confirme com o olho",
            detail=(
                "No PDV, antesala do caixa, botão “Abrir para testar”. Ele diz se a fila respondeu; "
                "se a gaveta abriu, quem sabe é você. Se a fila responder e a gaveta não abrir, "
                "o cabo dela na impressora é o primeiro lugar para olhar."
            ),
        ),
    )


#: Linha que separa o roteiro do .cmd do agente que vem dentro dele. O cmd.exe
#: nunca chega nela (o roteiro sai antes); o Python a procura para extrair o
#: agente byte a byte.
_INSTALLER_SEPARATOR = "::AGENTE-DO-BALCAO-ABAIXO::"


def _batch_literal(text: str) -> str:
    """Texto que o cmd.exe lê como está: ``%`` dobra e os operadores levam ``^``."""
    text = text.replace("%", "%%").replace("^", "^^")
    for char in "&|<>":
        text = text.replace(char, f"^{char}")
    return text


def windows_installer(guide: AgentInstallGuide) -> bytes:
    """O instalador de dois cliques do Windows, escrito a partir do comando da página.

    Um arquivo só: o roteiro confere o Python, extrai o agente que vem colado no
    fim (o mesmo arquivo do botão "Baixar counter_agent.py", conferido pelo
    carimbo), roda o ``--install`` que a página mostra, diz em português se deu
    certo e espera uma tecla. Dando certo, ele se apaga: rodado de novo depois de
    um token novo, gravaria o antigo por cima e o PDV levaria 401.

    Leva o mesmo que o comando: quando o gerente pareia, só o código de uma vez,
    e o token local da gaveta chega na troca dele (#5702); sem pareamento, o
    token. A credencial do relay nunca: ela nasce no balcão, quando o código é
    trocado.
    """
    if not guide.install_command or not guide.source_available:
        raise ValueError("Este terminal não tem instalador: veja o motivo na página.")
    python = _OS_RUNTIME["windows"]["python"]
    label = re.sub(r"[^\w .()-]", "", guide.terminal_label).strip() or guide.terminal_ref
    validity = (
        [f"echo  O código de pareamento deste arquivo vale até {guide.relay_pairing_expires_label}, uma vez só."]
        if guide.relay_pairing_expires_label
        else []
    )
    # Sem o código, o instalador serve a gaveta e a impressão, mas não liga os
    # tablets: diz isso no começo e no fim, sem fingir que ligou (#5739).
    no_code_lines = (
        [
            "echo  Este instalador foi baixado sem o código de ligação dos tablets.",
            "echo  Ele instala a gaveta e a impressão deste computador, mas não liga os tablets.",
            "echo  " + _batch_literal(guide.code_gap_why),
        ]
        if guide.code_gap
        else []
    )
    extract = (
        f"{python} -c \"import hashlib,sys;d=open(sys.argv[1],'rb').read();"
        f"a=d.split(b'::AGENTE'+b'-DO-BALCAO-ABAIXO::\\r\\n',1)[-1];"
        "ok=hashlib.sha256(a).hexdigest()[:8]==sys.argv[2];"
        "ok and open('counter_agent.py','wb').write(a);"
        f'sys.exit(0 if ok else 1)" "%~f0" {guide.source_build}'
    )
    script = [
        "@echo off",
        "chcp 65001 >nul",
        "setlocal",
        'cd /d "%~dp0"',
        "title Instalar o agente do balcão",
        "echo.",
        f"echo  Instalando o agente do balcão em {label}.",
        *validity,
        *no_code_lines,
        "echo.",
        f'{python} -c "import sys" >nul 2>&1',
        "if errorlevel 1 goto sem_python",
        extract,
        "if errorlevel 1 goto arquivo_incompleto",
        _batch_literal(guide.install_command),
        "if errorlevel 1 goto falhou",
        "echo.",
        "echo  Pronto. O agente do balcão está instalado neste computador.",
        *(["echo  Tablets ainda NÃO ligados: faltou o código de ligação."] if guide.code_gap else []),
        "echo  Volte à página do Admin e atualize para conferir.",
        "echo  Este instalador se apaga ao fechar: ele serve uma vez só.",
        "echo.",
        "echo  Aperte qualquer tecla para fechar.",
        "pause >nul",
        '(goto) 2>nul & del "%~f0"',
        ":sem_python",
        "echo  Não deu certo: falta o Python neste computador.",
        "echo  Abra a Microsoft Store, procure por Python, instale e abra este arquivo de novo.",
        "goto fim",
        ":arquivo_incompleto",
        "echo  Não deu certo: este instalador chegou incompleto.",
        "echo  Baixe outro na página do Admin e abra de novo.",
        "goto fim",
        ":falhou",
        "echo.",
        "echo  Não deu certo: a instalação parou. O motivo está nas linhas acima.",
        "echo  Faça o que elas pedem e abra este arquivo de novo, ou baixe outro na página do Admin.",
        ":fim",
        "echo.",
        "echo  Aperte qualquer tecla para fechar.",
        "pause >nul",
        "exit /b 1",
        _INSTALLER_SEPARATOR,
        "",
    ]
    # CRLF no roteiro: com LF puro o cmd.exe erra a busca de rótulos do goto.
    return "\r\n".join(script).encode("utf-8") + AGENT_SOURCE.read_bytes()


@lru_cache(maxsize=1)
def agent_source_build() -> str:
    """Mesma impressão digital que o agente calcula de si mesmo.

    Hash do conteúdo, não número escrito à mão: ninguém precisa lembrar de
    bumpar, e o carimbo da tela bate com o que o `/health` do balcão responde.
    O PDV compara os dois para dizer "agente desatualizado" ANTES de o operador
    tropeçar numa rota que o agente velho não tem (DEV-2026-1486). O arquivo só
    muda com deploy, que é processo novo: o cache vive o mesmo tanto.
    Vazio quando o deploy não trouxe o arquivo.
    """
    return agent_source_sha256()[:8]


@lru_cache(maxsize=1)
def agent_source_sha256() -> str:
    """O sha256 inteiro do arquivo do agente: o balcão confere o download contra ele (#5618)."""
    import hashlib

    if not AGENT_SOURCE.is_file():
        return ""
    return hashlib.sha256(AGENT_SOURCE.read_bytes()).hexdigest()


_OPERATOR_BASE_URL_SETTINGS = (
    "SHOPMAN_POS_BASE_URL",
    "SHOPMAN_ORDERS_BASE_URL",
    "SHOPMAN_KDS_BASE_URL",
    "SHOPMAN_PRODUCTION_BASE_URL",
    "SHOPMAN_MARKETING_BASE_URL",
    "SHOPMAN_BI_BASE_URL",
    "SHOPMAN_PURCHASE_BASE_URL",
)


def operator_origins() -> tuple[str, ...]:
    """Origem exata de cada app operacional autorizado a falar com o agente.

    O agente continua preso à loopback. Esta lista não o publica: apenas evita
    que o CORS transforme ``/print`` numa exclusividade acidental do PDV quando
    Produção, Gestor ou outro app autorizado roda no mesmo dispositivo.
    """
    from urllib.parse import urlsplit

    origins: list[str] = []
    for setting_name in _OPERATOR_BASE_URL_SETTINGS:
        value = str(getattr(settings, setting_name, "") or "").strip()
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            continue
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in origins:
            origins.append(origin)
    return tuple(origins)
