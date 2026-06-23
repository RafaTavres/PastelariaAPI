from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Request
from typing import Optional, Dict, Any
from datetime import datetime
import json
from infra.orm.AuditoriaModel import AuditoriaDB


class AuditoriaService:
    """Servico para registrar auditoria de acessos e acoes."""

    @staticmethod
    def _extrair_dados_request(request: Optional[Request]):
        ip_address = None
        user_agent = None

        if request:
            forwarded_for = request.headers.get("X-Forwarded-For")

            if forwarded_for:
                ip_address = forwarded_for.split(",")[0].strip()
            elif request.client:
                ip_address = request.client.host

            user_agent = request.headers.get("User-Agent")

        return ip_address, user_agent

    @staticmethod
    def _serializar_dados(dados: Optional[Dict[str, Any]]) -> Optional[str]:
        if not dados:
            return None

        if hasattr(dados, "__table__"):
            dados = {
                column.name: getattr(dados, column.name)
                for column in dados.__table__.columns
            }

        return json.dumps(dados, default=str)

    @staticmethod
    def _criar_auditoria(
        funcionario_id: int,
        acao: str,
        recurso: str,
        recurso_id: Optional[int] = None,
        dados_antigos: Optional[Dict[str, Any]] = None,
        dados_novos: Optional[Dict[str, Any]] = None,
        request: Optional[Request] = None
    ) -> AuditoriaDB:
        ip_address, user_agent = AuditoriaService._extrair_dados_request(request)

        return AuditoriaDB(
            funcionario_id=funcionario_id,
            acao=acao,
            recurso=recurso,
            recurso_id=recurso_id,
            dados_antigos=AuditoriaService._serializar_dados(dados_antigos),
            dados_novos=AuditoriaService._serializar_dados(dados_novos),
            ip_address=ip_address,
            user_agent=user_agent,
            data_hora=datetime.now()
        )

    @staticmethod
    def registrar_acao(
        db: Session,
        funcionario_id: int,
        acao: str,
        recurso: str,
        recurso_id: Optional[int] = None,
        dados_antigos: Optional[Dict[str, Any]] = None,
        dados_novos: Optional[Dict[str, Any]] = None,
        request: Optional[Request] = None
    ) -> bool:
        try:
            auditoria = AuditoriaService._criar_auditoria(
                funcionario_id=funcionario_id,
                acao=acao,
                recurso=recurso,
                recurso_id=recurso_id,
                dados_antigos=dados_antigos,
                dados_novos=dados_novos,
                request=request
            )
            db.add(auditoria)
            db.commit()
            return True

        except Exception:
            db.rollback()
            return False

    @staticmethod
    async def registrar_acao_async(
        db: AsyncSession,
        funcionario_id: int,
        acao: str,
        recurso: str,
        recurso_id: Optional[int] = None,
        dados_antigos: Optional[Dict[str, Any]] = None,
        dados_novos: Optional[Dict[str, Any]] = None,
        request: Optional[Request] = None
    ) -> bool:
        try:
            auditoria = AuditoriaService._criar_auditoria(
                funcionario_id=funcionario_id,
                acao=acao,
                recurso=recurso,
                recurso_id=recurso_id,
                dados_antigos=dados_antigos,
                dados_novos=dados_novos,
                request=request
            )
            db.add(auditoria)
            await db.commit()
            return True

        except Exception:
            await db.rollback()
            return False
