from sqlalchemy import Column, DECIMAL, Integer, DateTime, ForeignKey, VARCHAR, UniqueConstraint
from infra.database import Base


class RecebimentoDB(Base):
    __tablename__ = "tb_recebimento"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    data_hora = Column(DateTime, nullable=False)
    funcionario_id = Column(Integer, ForeignKey("tb_funcionario.id", ondelete="RESTRICT"), nullable=False)
    cliente_id = Column(Integer, ForeignKey("tb_cliente.id", ondelete="RESTRICT"), nullable=True, default=None)
    valor_total = Column(DECIMAL(10, 2), nullable=False)
    desconto = Column(DECIMAL(10, 2), nullable=False, default=0)
    acrescimo = Column(DECIMAL(10, 2), nullable=False, default=0)
    valor_final = Column(DECIMAL(10, 2), nullable=False)
    observacao = Column(VARCHAR(255), nullable=True)


class RecebimentoComandaDB(Base):
    __tablename__ = "tb_recebimento_comanda"
    __table_args__ = (
        UniqueConstraint("comanda_id", name="uq_recebimento_comanda_comanda_id"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    recebimento_id = Column(Integer, ForeignKey("tb_recebimento.id", ondelete="RESTRICT"), nullable=False)
    comanda_id = Column(Integer, ForeignKey("tb_comanda.id", ondelete="RESTRICT"), nullable=False)
    valor_comanda = Column(DECIMAL(10, 2), nullable=False)
