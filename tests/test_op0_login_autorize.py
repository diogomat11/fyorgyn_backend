"""
QA — Login Autorize Bradesco: autenticador em 2 etapas
(backend/docs/plano_login_autorize_2etapas.md, QA-01..QA-09)

Padrão da casa (cf. test_mfa_bradesco.py): lógica pura com dublês, SEM
rede/browser. As dependências do módulo op0_login (selenium, config.settings,
config.constants, core.selenium_helpers) são substituídas por fakes em
sys.modules antes do import e restauradas no teardown; core.exceptions e
config.constants REAIS são carregados por arquivo (módulos puros) para
validar o contrato de prefixo e os seletores.

Cobre:
- sessao_autorize_valida (core/session_check.py): allowlist com domínio apex
  sem www + check de tela de login no PATH (loginPrestador na query não conta);
- contrato dos seletores do constants.py real;
- run(): ordem das 2 etapas, skip quando já logado, erros fatais
  (LOGIN_REJEITADO) para credencial ausente/recusada/senha expirada.
"""
import importlib.util
import os
import sys
import time
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_BRADESCO = os.path.join(_REPO, "Local_worker", "Worker", "1-bradesco")
_OP0_PATH = os.path.join(_BRADESCO, "op_autorize", "op0_login.py")
_CONSTANTS_PATH = os.path.join(_BRADESCO, "config", "constants.py")
_EXCEPTIONS_PATH = os.path.join(_BRADESCO, "core", "exceptions.py")
_SESSION_CHECK_PATH = os.path.join(_BRADESCO, "core", "session_check.py")

# URLs do cenário (mesmas formas do HAR login_AUTORIZE.har + diag 28/12/2026)
URL_LOGIN = "https://www.polimed.com.br/autenticadorOrizon/loginAutenticador"
URL_AUTH_SSO = "https://polimed.com.br/autenticadorOrizon/authSSO"
URL_HOME = ("https://polimed.com.br/autorize/prestadores/home"
            "?tokenHashUsuario=jwt&loginPrestador=USER&numeroEms=571")
URL_SENHA_EXPIRADA = "https://polimed.com.br/autorize/senha-expira"
URL_BLOQUEIO = "https://polimed.com.br/autorize/block-session"


def _carregar(nome, caminho):
    """Carrega um módulo puro direto do arquivo (sem sys.path)."""
    spec = importlib.util.spec_from_file_location(nome, caminho)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── QA-01: sessao_autorize_valida (função pura — core/session_check.py) ──────

session_check = _carregar("session_check_ut", _SESSION_CHECK_PATH)
valida = session_check.sessao_autorize_valida


def test_sessao_valida_home_apex_sem_www():
    """Nova home pós-login fica no domínio apex e carrega loginPrestador na
    query — os dois falsos-negativos que forçavam re-login em todo job."""
    assert valida(URL_HOME) is True


def test_sessao_valida_url_com_www():
    assert valida("https://www.polimed.com.br/autorize/prestadores/iframe/senha/solicitacao_senha_externa") is True


def test_sessao_invalida_tela_de_login_no_path():
    assert valida(URL_LOGIN) is False
    assert valida(URL_AUTH_SSO) is False


def test_sessao_invalida_outros_dominios():
    assert valida("https://portal.orizon.com.br/fature/prestador.html#/guias") is False
    assert valida("about:blank") is False
    assert valida("") is False


def test_sessao_query_com_login_nao_zera_autenticado():
    """'login' na QUERY (loginPrestador) não conta — só o PATH decide."""
    assert valida("https://polimed.com.br/autorize/#/home?next=/login") is True


# ── QA-02: contrato dos seletores (constants.py real) ────────────────────────

constants_reais = _carregar("constants_reais_ut", _CONSTANTS_PATH)


def test_contrato_seletores_login_2_etapas():
    assert constants_reais.LOGIN_FIELD_IDENTIFICACAO_ID == "login"
    assert constants_reais.LOGIN_BUTTON_IDENTIFICACAO_XPATH == "//*[@id='formIdentificacao']/button"
    assert constants_reais.LOGIN_FIELD_PASSWORD_ID == "senha"
    assert constants_reais.LOGIN_BUTTON_XPATH == "//*[@id='formLogin']/button"
    assert constants_reais.LOGIN_SUCESSO_URL_PARCIAL == "/autorize/prestadores/home"
    assert constants_reais.LOGIN_SENHA_EXPIRADA_URL_PARCIAL == "/autorize/senha-expira"
    assert constants_reais.LOGIN_BLOQUEIO_URL_PARCIAL == "/autorize/block-session"
    assert "erro-titulo" in constants_reais.LOGIN_ERRO_TITULO_XPATH


def test_seletor_antigo_removido():
    """Fluxo antigo descartado (decisão lean: sem código morto/fallback)."""
    assert not hasattr(constants_reais, "LOGIN_FIELD_USERNAME")


# ── Dublês do op0_login (fakes de selenium/config/helpers em sys.modules) ────

class _FakeTimeout(Exception):
    pass


@pytest.fixture
def op0_env():
    """Monta os fakes, carrega op0_login.py e restaura sys.modules no fim."""
    By = types.SimpleNamespace(ID="by-id", XPATH="by-xpath")
    Keys = types.SimpleNamespace(ESCAPE="<ESC>")

    class FakeWebDriverWait:
        def __init__(self, driver, timeout):
            self._driver = driver
            self._deadline = time.monotonic() + float(timeout or 0.2)

        def until(self, fn):
            while True:
                if fn(self._driver):
                    return True
                if time.monotonic() >= self._deadline:
                    raise _FakeTimeout("timeout aguardando condição (fake)")
                time.sleep(0.02)

    class FakeActionChains:
        def __init__(self, driver):
            self._driver = driver

        def send_keys(self, *keys):
            return self

        def perform(self):
            return None

    class DriverFake:
        """Driver com estados controláveis: elementos presentes, textos,
        navegação simulada ao clicar em botões (url_map) e redirect no get()."""

        def __init__(self):
            self.current_url = "about:blank"
            self.window_handles = ["h0"]
            self.switch_to = MagicMock()
            self.elementos = set()      # (by, value) presentes/clicáveis
            self.textos = {}            # (by, value) → texto do elemento
            self.url_map = {}           # value do clique → URL após o clique
            self.get_redirect = None     # URL que o "servidor" devolve no get()

        def get(self, url):
            self.current_url = self.get_redirect or url

        def on_click(self, by, value):
            novo = self.url_map.get(value)
            if novo is not None:
                self.current_url = novo

        def find_element(self, by, value):
            el = MagicMock()
            el.text = self.textos.get((by, value), "")
            return el

    calls = []      # ações de fluxo (aguardar/preencher/clicar), em ordem
    digitados = {}  # (by, value) → texto enviado

    helpers = types.ModuleType("core.selenium_helpers")

    def aguardar_clicavel(driver, by, value, timeout=20):
        if (by, value) not in driver.elementos:
            raise _FakeTimeout(f"aguardar_clicavel: {value} ausente")
        calls.append(("aguardar", by, value))
        return MagicMock()

    def preencher_input(driver, by, value, texto, clear=True, timeout=20):
        if (by, value) not in driver.elementos:
            raise _FakeTimeout(f"preencher_input: {value} ausente")
        calls.append(("preencher", by, value))
        digitados[(by, value)] = str(texto)
        return MagicMock()

    def clicar_elemento(driver, by, value, timeout=20, js_fallback=True):
        if (by, value) not in driver.elementos:
            raise _FakeTimeout(f"clicar_elemento: {value} ausente")
        calls.append(("clicar", by, value))
        driver.on_click(by, value)
        return MagicMock()

    def elemento_existe(driver, by, value, timeout=3):
        return (by, value) in driver.elementos

    helpers.aguardar_clicavel = aguardar_clicavel
    helpers.preencher_input = preencher_input
    helpers.clicar_elemento = clicar_elemento
    helpers.elemento_existe = elemento_existe

    # config.settings fake (evita dotenv) e config.constants com literais
    # REAIS + timeouts curtos (testes rápidos).
    settings = types.ModuleType("config.settings")
    settings.PORTAL_URL = URL_LOGIN
    reais = _carregar("constants_para_fake_ut", _CONSTANTS_PATH)
    fake_constants = types.ModuleType("config.constants")
    for k, v in vars(reais).items():
        if not k.startswith("__"):
            setattr(fake_constants, k, v)
    fake_constants.DEFAULT_TIMEOUT = 0.3
    fake_constants.SHORT_TIMEOUT = 0.3
    fake_constants.LONG_TIMEOUT = 0.6

    exceptions_reais = _carregar("exceptions_reais_ut", _EXCEPTIONS_PATH)

    def _mod(nome, **attrs):
        m = types.ModuleType(nome)
        m.__path__ = []
        for k, v in attrs.items():
            setattr(m, k, v)
        return m

    injetados = {
        "selenium": _mod("selenium"),
        "selenium.webdriver": _mod("selenium.webdriver"),
        "selenium.webdriver.common": _mod("selenium.webdriver.common"),
        "selenium.webdriver.common.by": _mod("selenium.webdriver.common.by", By=By),
        "selenium.webdriver.common.keys": _mod("selenium.webdriver.common.keys", Keys=Keys),
        "selenium.webdriver.common.action_chains": _mod(
            "selenium.webdriver.common.action_chains", ActionChains=FakeActionChains),
        "selenium.webdriver.support": _mod("selenium.webdriver.support"),
        "selenium.webdriver.support.ui": _mod(
            "selenium.webdriver.support.ui", WebDriverWait=FakeWebDriverWait),
        "config": _mod("config"),
        "config.settings": settings,
        "config.constants": fake_constants,
        "core": _mod("core"),
        "core.selenium_helpers": helpers,
        "core.exceptions": exceptions_reais,
    }
    salvos = {k: sys.modules.get(k) for k in injetados}
    sys.modules.update(injetados)

    op0 = _carregar("op0_login_ut", _OP0_PATH)
    try:
        yield SimpleNamespace(
            mod=op0, By=By, C=fake_constants, Driver=DriverFake,
            calls=calls, digitados=digitados,
            LoginFailedError=exceptions_reais.LoginFailedError,
        )
    finally:
        for nome, original in salvos.items():
            if original is None:
                sys.modules.pop(nome, None)
            else:
                sys.modules[nome] = original
        sys.modules.pop("op0_login_ut", None)


def _scraper(op0_env, driver, usuario="USER", senha="PASS"):
    scraper = MagicMock()
    scraper.username = usuario
    scraper.password = senha
    scraper.driver = driver
    return scraper


def _driver_login_2_etapas(op0_env):
    """Tela de identificação + tela de senha presentes; cliques navegam
    até a home do Autorize (mesma forma do HAR)."""
    By, C = op0_env.By, op0_env.C
    d = op0_env.Driver()
    d.elementos = {
        (By.ID, C.LOGIN_FIELD_IDENTIFICACAO_ID),
        (By.XPATH, C.LOGIN_BUTTON_IDENTIFICACAO_XPATH),
        (By.ID, C.LOGIN_FIELD_PASSWORD_ID),
        (By.XPATH, C.LOGIN_BUTTON_XPATH),
    }
    d.url_map = {
        C.LOGIN_BUTTON_IDENTIFICACAO_XPATH: URL_AUTH_SSO,
        C.LOGIN_BUTTON_XPATH: URL_HOME,
    }
    return d


# ── QA-03..QA-09: run() do op0_login ─────────────────────────────────────────

def test_run_sem_credenciais_fatal_login_rejeitado(op0_env):
    driver = op0_env.Driver()
    with pytest.raises(op0_env.LoginFailedError, match="LOGIN_REJEITADO: Credenciais Bradesco ausentes"):
        op0_env.mod.run(_scraper(op0_env, driver, usuario=None, senha=None), {"job_id": 1})


def test_run_fluxo_completo_ordem_das_duas_etapas(op0_env):
    C = op0_env.C
    d = _driver_login_2_etapas(op0_env)
    res = op0_env.mod.run(_scraper(op0_env, d), {"job_id": 1})

    assert res == []
    fluxo = [(tipo, value) for (tipo, by, value) in op0_env.calls]
    assert fluxo == [
        ("preencher", C.LOGIN_FIELD_IDENTIFICACAO_ID),      # 1) id="login"
        ("clicar", C.LOGIN_BUTTON_IDENTIFICACAO_XPATH),    #     botão #formIdentificacao
        ("aguardar", C.LOGIN_FIELD_PASSWORD_ID),            # 2) tela authSSO carregada
        ("preencher", C.LOGIN_FIELD_PASSWORD_ID),           #     id="senha"
        ("clicar", C.LOGIN_BUTTON_XPATH),                  #     botão #formLogin
    ]
    # Credenciais corretas nos campos certos (etapa 1 = login, etapa 2 = senha)
    assert op0_env.digitados[(op0_env.By.ID, C.LOGIN_FIELD_IDENTIFICACAO_ID)] == "USER"
    assert op0_env.digitados[(op0_env.By.ID, C.LOGIN_FIELD_PASSWORD_ID)] == "PASS"


def test_run_pula_login_quando_url_ja_e_home(op0_env):
    d = op0_env.Driver()
    d.get_redirect = URL_HOME  # sessão ativa: o autenticador devolve a home
    res = op0_env.mod.run(_scraper(op0_env, d), {"job_id": 1})
    assert res == []
    assert op0_env.calls == []  # nenhuma interação com o formulário


def test_run_pula_login_quando_botao_sair_presente(op0_env):
    By = op0_env.By
    d = op0_env.Driver()
    d.elementos = {(By.XPATH, op0_env.mod.SAIR_XPATH)}  # sem campo login + botão Sair
    res = op0_env.mod.run(_scraper(op0_env, d), {"job_id": 1})
    assert res == []
    assert op0_env.calls == []


def test_run_senha_exirada_fatal_especifico(op0_env):
    C = op0_env.C
    d = _driver_login_2_etapas(op0_env)
    d.url_map[C.LOGIN_BUTTON_XPATH] = URL_SENHA_EXPIRADA
    with pytest.raises(op0_env.LoginFailedError, match="Senha expirada"):
        op0_env.mod.run(_scraper(op0_env, d), {"job_id": 1})


def test_run_sessao_unica_bloqueada_fatal_especifico(op0_env):
    """Sessão única/LGPD: pós-senha o portal redireciona para /autorize/
    block-session SEM botão derrubar — fatal com mensagem acionável
    (logoff na sessão anterior ou aguardar ~30 min)."""
    C = op0_env.C
    d = _driver_login_2_etapas(op0_env)
    d.url_map[C.LOGIN_BUTTON_XPATH] = URL_BLOQUEIO
    with pytest.raises(op0_env.LoginFailedError, match="sessão ativa com este usuário"):
        op0_env.mod.run(_scraper(op0_env, d), {"job_id": 1})


def test_run_credencial_invalida_na_tela_de_senha(op0_env):
    """POST autenticar rejeitado: permanece na authSSO com span.erro-titulo."""
    By, C = op0_env.By, op0_env.C
    d = _driver_login_2_etapas(op0_env)
    d.url_map.pop(C.LOGIN_BUTTON_XPATH)  # clique não navega (login recusado)
    d.elementos.add((By.XPATH, C.LOGIN_ERRO_TITULO_XPATH))
    d.textos[(By.XPATH, C.LOGIN_ERRO_TITULO_XPATH)] = "Usuário ou senha inválidos"

    with pytest.raises(op0_env.LoginFailedError, match="LOGIN_REJEITADO: Usuário ou senha inválidos"):
        op0_env.mod.run(_scraper(op0_env, d), {"job_id": 1})


def test_run_login_inexistente_erro_na_etapa_de_identificacao(op0_env):
    """POST identificarUsuario recusado: a tela de senha nunca chega."""
    By, C = op0_env.By, op0_env.C
    d = _driver_login_2_etapas(op0_env)
    d.elementos.discard((By.ID, C.LOGIN_FIELD_PASSWORD_ID))
    d.elementos.add((By.XPATH, C.LOGIN_ERRO_TITULO_XPATH))
    d.textos[(By.XPATH, C.LOGIN_ERRO_TITULO_XPATH)] = "Usuário não localizado"

    with pytest.raises(op0_env.LoginFailedError, match="LOGIN_REJEITADO: Usuário não localizado"):
        op0_env.mod.run(_scraper(op0_env, d), {"job_id": 1})


def test_run_falha_sem_erro_reconhecido_diagnostico_com_url(op0_env):
    """Home não alcançada e nenhum erro visível → fatal com URL final no log."""
    C = op0_env.C
    d = _driver_login_2_etapas(op0_env)
    d.url_map.pop(C.LOGIN_BUTTON_XPATH)  # fica na authSSO, sem mensagem
    with pytest.raises(op0_env.LoginFailedError, match="Login não concluído"):
        op0_env.mod.run(_scraper(op0_env, d), {"job_id": 1})
