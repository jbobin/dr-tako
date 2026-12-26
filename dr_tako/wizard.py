"""Ask which model the agents use: at the first run, or with `dr-tako setup`."""
from dr_tako import configure
from dr_tako import paths
from dr_tako import sandboxes
from dr_tako import settings

ACCOUNTS = {"claude": "anthropic", "codex": "openai"}

def choices():
    """(label, {agent: (engine, model)}) for every option that can work on this machine."""
    found = [(engine, model) for engine in sandboxes.ENDPOINTS for model in sandboxes.get_models(engine)]
    names = {"llamacpp": "llama.cpp", "ollama": "Ollama"}
    options = [(f"{model} on Ollama's servers, over the internet" if settings.leaves_computer("x.model", model)
                else f"{model} on {names[engine]}, on this machine", {a: (engine, model) for a in settings.MODEL_AGENTS})
               for engine, model in found]
    for other, vendor in (("anthropic", "Anthropic"), ("openai", "OpenAI")):
        options.append((f"your accounts: Claude Code with Anthropic, Codex with OpenAI, OpenCode with {vendor}",
                        {a: (ACCOUNTS.get(a, other), None) for a in settings.MODEL_AGENTS}))
    return options

def apply(document, picked):
    for agent, (engine, model) in picked.items():
        local = engine in settings.LOCAL_ENGINES
        box = document["sandboxes"][agent]
        if agent in settings.OWN_MODEL_AGENTS and box.get("engine") == "builtin" and engine != "builtin":
            box["kit_hosts"] = "block"  # what its own models needed open is not needed by another
        document["sandboxes"][agent].update(engine=engine, model=model,
                                            host_services=[settings.MODEL_SERVICE] if local else [])

def choose_model(ask=input):
    options = choices()
    print("Which model should the agents use?")
    if not any(engine in settings.LOCAL_ENGINES and not settings.leaves_computer("x.model", model)
               for _, picked in options for engine, model in picked.values()):
        print("  (No local model answered: start llama.cpp or Ollama to see it here.)")
    for number, (label, _) in enumerate(options, 1):
        print(f"  {number}. {label}")
    print("For a company LLM gateway, fill `gateway` in lab.json and use `dr-tako run --model gateway`.")
    while True:
        answer = ask(f"Number [1-{len(options)}], or Enter to keep the current settings: ").strip()
        if not answer:
            break
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            document = settings.load()
            expected = settings.revision(document)
            apply(document, options[int(answer) - 1][1])
            configure.commit(document, expected)
            print(f"Saved in {settings.PATH}. Change it later with `dr-tako setup`.")
            break
    (paths.HOME / "choose-model").unlink(missing_ok=True)
