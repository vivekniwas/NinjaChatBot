"""Live local smoke test. Requires a GGUF model and llama-cpp-python."""
import asyncio
from embedded_llm import EmbeddedRuntime
from diagnostics import progress_scope

async def main():
    with progress_scope(lambda event: print(event,flush=True)):
        result=await EmbeddedRuntime().generate([{'role':'user','content':'Explain free cash flow in one sentence.'}])
        print(result)

if __name__=='__main__':
    asyncio.run(main())
