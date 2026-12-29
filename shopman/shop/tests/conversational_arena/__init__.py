"""A arena: o campo onde o núcleo e a arquitetura rival jogam com as mesmas regras.

Neutra: nada aqui ajusta um dos lados. As lojas falsas, o relógio, as quedas e o juiz são os mesmos; cada
lado entra pelo próprio contrato (`sides.py`). O juiz olha desfecho (o que a loja gravou, o que o cliente
leu, o que a IA viu), nunca a forma interna de um lado.

- `sides.py`: os dois lados montados sobre o mesmo mundo falso, e o juiz neutro.
- `stories.py` e `p1.py`: os seis "nunca", contados por lado, em histórias sorteadas.
- `p2.py` e `yes_*.json`: a leitura do sim, com rótulo e motivo.
- `p3.py` e `journeys_train.json`: cliente simulado por roteiro, com verificação do desfecho e transcrição às cegas.

As metades guardadas (situações do sim e jornadas) e os scripts que as montam ficam fora do repositório.
- `ai.py`: a única função de IA, `(instrução, material, forma) -> JSON`, e o adaptador pago.
"""
