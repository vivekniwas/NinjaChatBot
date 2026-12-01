import os
from dotenv import load_dotenv
load_dotenv()
def env(key,default=''): return os.getenv(key,default)
