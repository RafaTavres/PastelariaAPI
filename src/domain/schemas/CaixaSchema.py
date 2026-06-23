from pydantic import BaseModel, ConfigDict, Field
from typing import List, Optional
from datetime import datetime
from domain.schemas.FuncionarioSchema import FuncionarioResponse
from domain.schemas.ClienteSchema import ClienteResponse
from domain.schemas.ProdutoSchema import ProdutoResponse


class CaixaSelecaoComandasRequest(BaseModel):
    comanda_ids: Optional[List[int]] = None
    numeros_comandas: Optional[List[str]] = None


class CaixaProdutoComandaResponse(BaseModel):
    id: int
    comanda_id: int
    produto_id: int
    produto: Optional[ProdutoResponse] = None
    funcionario_id: int
    funcionario: Optional[FuncionarioResponse] = None
    quantidade: int
    valor_unitario: float
    valor_total: float


class CaixaComandaDetalheResponse(BaseModel):
    id: int
    comanda: str
    data_hora: datetime
    status: int
    funcionario_id: int
    funcionario: Optional[FuncionarioResponse] = None
    cliente_id: Optional[int] = None
    cliente: Optional[ClienteResponse] = None
    produtos: List[CaixaProdutoComandaResponse]
    valor_total: float


class CaixaResumoResponse(BaseModel):
    comandas: List[CaixaComandaDetalheResponse]
    quantidade_comandas: int
    valor_total: float


class RecebimentoCreate(BaseModel):
    comanda_ids: Optional[List[int]] = None
    numeros_comandas: Optional[List[str]] = None
    cliente_id: Optional[int] = None
    desconto: float = Field(0, ge=0)
    acrescimo: float = Field(0, ge=0)
    observacao: Optional[str] = None


class RecebimentoUpdate(BaseModel):
    cliente_id: Optional[int] = None
    desconto: Optional[float] = Field(None, ge=0)
    acrescimo: Optional[float] = Field(None, ge=0)
    observacao: Optional[str] = None


class RecebimentoComandaResponse(BaseModel):
    comanda_id: int
    comanda: str
    valor_comanda: float
    detalhe: CaixaComandaDetalheResponse


class RecebimentoResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    data_hora: datetime
    funcionario_id: int
    funcionario: Optional[FuncionarioResponse] = None
    cliente_id: Optional[int] = None
    cliente: Optional[ClienteResponse] = None
    valor_total: float
    desconto: float
    acrescimo: float
    valor_final: float
    observacao: Optional[str] = None
    comandas: List[RecebimentoComandaResponse]


class ComprovantePagamentoResponse(RecebimentoResponse):
    mensagem: str = "Pagamento realizado com sucesso"
