"""As provas do núcleo da conversa (`shopman/shop/conversational/kernel/`).

Nada aqui lê o núcleo: lojas, cascas e IA são falsas e escritas só contra os contratos.

- `world.py`: relógio, casca (com e sem botão), IA roteirizada, loja-base e o juiz dos invariantes.
- `bakery.py` e `hardware.py`: as duas lojas falsas, com estado de verdade.
- `conversations.py`: as dezoito conversas de `rastros.md`, com os ramos, e as provas vizinhas.
- `invariants.py`: histórias sorteadas com semente fixa.
- `locks.py`: as travas de forma do núcleo.
- `judge.py`: roda todas as provas contra um núcleo e devolve o que reprovou.
- `reference.py`: um núcleo mínimo de referência, só para o juiz do juiz; não é o núcleo do produto.
- `mutants.py`: núcleos de mentira, cada um com UM defeito, que as provas têm de reprovar.
"""
