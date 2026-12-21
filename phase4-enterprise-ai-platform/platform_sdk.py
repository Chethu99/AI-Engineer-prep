import httpx


class PlatformClientError(Exception):

  def __init__(self, status_code: int, detail: str):
    self.status_code = status_code
    self.detail = detail
    super().__init__(f"HTTP {status_code}: {detail}")


class EnterpriseAIClient:
  """Drop-in internal SDK for calling the Enterprise AI Platform Gateway."""

  def __init__(
      self, api_key: str, base_url: str = "http://127.0.0.1:8002"
  ):
    self.api_key = api_key
    self.base_url = base_url.rstrip("/")

  def chat(self, prompt: str, tier: str = "fast") -> dict:
    resp = httpx.post(
        f"{self.base_url}/v1/chat",
        headers={
            "X-Api-Key": self.api_key,
            "Content-Type": "application/json",
        },
        json={"prompt": prompt, "tier": tier},
        timeout=30.0,
    )
    if resp.status_code != 200:
      detail = resp.json().get("detail", resp.text)
      raise PlatformClientError(resp.status_code, detail)
    return resp.json()

  def get_slo_report(self) -> dict:
    resp = httpx.get(f"{self.base_url}/v1/governance/slo", timeout=10.0)
    resp.raise_for_status()
    return resp.json()
