"""O núcleo da conversa: a loja oferece, a IA pede, a loja executa.

``contracts.py`` diz o que atravessa cada porta, ``turn.py`` é o turno (uma função pública, ``turn``),
``wire.py`` é a fronteira com a IA. Sobre uma função de IA qualquer, ``model.py`` atende (com ``instruction.md``)
e ``ears.py`` confere o sim e a fala. Só biblioteca padrão.
"""
