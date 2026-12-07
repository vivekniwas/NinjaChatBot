"""Default embedded inference; optional existing BeeAI provider."""
import os

def create_model():
    provider = os.getenv('LLM_PROVIDER', 'embedded').lower()
    if provider == 'embedded':
        from embedded_chat_model import EmbeddedChatModel
        return EmbeddedChatModel()
    if provider in {'beeai','ollama'}:
        from beeai_framework.backend import ChatModel
        return ChatModel.from_name(os.getenv('BEEAI_MODEL', 'ollama:granite4.1:8b'))
    raise ValueError(f'Unsupported LLM_PROVIDER: {provider}')
