from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_
from typing import List, Optional
from datetime import datetime, time
from decimal import Decimal, ROUND_HALF_UP

from domain.schemas.AuthSchema import FuncionarioAuth
from domain.schemas.CaixaSchema import (
    CaixaSelecaoComandasRequest,
    CaixaResumoResponse,
    CaixaComandaDetalheResponse,
    CaixaProdutoComandaResponse,
    RecebimentoCreate,
    RecebimentoUpdate,
    RecebimentoResponse,
    RecebimentoComandaResponse,
    ComprovantePagamentoResponse
)
from domain.schemas.ComandaSchema import FuncionarioResponse, ClienteResponse, ProdutoResponse
from infra.database import get_async_db
from infra.dependencies import require_group
from infra.rate_limit import limiter, get_rate_limit
from infra.orm.ComandaModel import ComandaDB, ComandaProdutoDB
from infra.orm.ProdutoModel import ProdutoDB
from infra.orm.FuncionarioModel import FuncionarioDB
from infra.orm.ClienteModel import ClienteDB
from infra.orm.RecebimentoModel import RecebimentoDB, RecebimentoComandaDB
from services.AuditoriaService import AuditoriaService

router = APIRouter()
CENTAVOS = Decimal("0.01")


def _decimal(valor) -> Decimal:
    return Decimal(str(valor or 0)).quantize(CENTAVOS, rounding=ROUND_HALF_UP)


def _float(valor) -> float:
    return float(_decimal(valor))


def _parse_data(valor: Optional[str], campo: str, fim_do_dia: bool = False) -> Optional[datetime]:
    if not valor:
        return None

    try:
        if len(valor) == 10:
            data = datetime.strptime(valor, "%Y-%m-%d").date()
            return datetime.combine(data, time.max if fim_do_dia else time.min)

        return datetime.fromisoformat(valor)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{campo} inválida. Use YYYY-MM-DD ou formato ISO."
        )


def _funcionario_response(funcionario: Optional[FuncionarioDB]) -> Optional[FuncionarioResponse]:
    if not funcionario:
        return None

    return FuncionarioResponse(
        id=funcionario.id,
        nome=funcionario.nome,
        matricula=funcionario.matricula,
        cpf=funcionario.cpf,
        telefone=funcionario.telefone,
        grupo=funcionario.grupo
    )


def _cliente_response(cliente: Optional[ClienteDB]) -> Optional[ClienteResponse]:
    if not cliente:
        return None

    return ClienteResponse(
        id=cliente.id,
        nome=cliente.nome,
        cpf=cliente.cpf,
        telefone=cliente.telefone
    )


def _produto_response(produto: Optional[ProdutoDB]) -> Optional[ProdutoResponse]:
    if not produto:
        return None

    return ProdutoResponse(
        id=produto.id,
        nome=produto.nome,
        descricao=produto.descricao,
        foto=produto.foto,
        valor_unitario=produto.valor_unitario
    )


async def _buscar_cliente(db: AsyncSession, cliente_id: Optional[int]) -> Optional[ClienteDB]:
    if cliente_id is None:
        return None

    result = await db.execute(select(ClienteDB).where(ClienteDB.id == cliente_id))
    cliente = result.scalar_one_or_none()
    if not cliente:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cliente não encontrado"
        )

    return cliente


async def _buscar_comandas_por_selecao(
    db: AsyncSession,
    comanda_ids: Optional[List[int]] = None,
    numeros_comandas: Optional[List[str]] = None
) -> List[ComandaDB]:
    ids = list(dict.fromkeys(comanda_ids or []))
    numeros = list(dict.fromkeys(numero.strip() for numero in (numeros_comandas or []) if numero.strip()))

    if not ids and not numeros:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Informe ao menos uma comanda por ID ou número"
        )

    filtros = []
    if ids:
        filtros.append(ComandaDB.id.in_(ids))
    if numeros:
        filtros.append(ComandaDB.comanda.in_(numeros))

    result = await db.execute(select(ComandaDB).where(or_(*filtros)))
    comandas = list({comanda.id: comanda for comanda in result.scalars().all()}.values())

    ids_encontrados = {comanda.id for comanda in comandas}
    numeros_encontrados = {comanda.comanda for comanda in comandas}
    ids_faltando = [id for id in ids if id not in ids_encontrados]
    numeros_faltando = [numero for numero in numeros if numero not in numeros_encontrados]

    if ids_faltando or numeros_faltando:
        detalhes = []
        if ids_faltando:
            detalhes.append(f"IDs: {ids_faltando}")
        if numeros_faltando:
            detalhes.append(f"números: {numeros_faltando}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Comanda(s) não encontrada(s): {', '.join(detalhes)}"
        )

    return comandas


async def _montar_resumo_comandas(
    db: AsyncSession,
    comandas: List[ComandaDB]
) -> CaixaResumoResponse:
    if not comandas:
        return CaixaResumoResponse(comandas=[], quantidade_comandas=0, valor_total=0)

    comanda_ids = [comanda.id for comanda in comandas]
    funcionario_ids = {comanda.funcionario_id for comanda in comandas if comanda.funcionario_id}
    cliente_ids = {comanda.cliente_id for comanda in comandas if comanda.cliente_id}

    funcionarios = {}
    if funcionario_ids:
        result = await db.execute(select(FuncionarioDB).where(FuncionarioDB.id.in_(funcionario_ids)))
        funcionarios = {funcionario.id: funcionario for funcionario in result.scalars().all()}

    clientes = {}
    if cliente_ids:
        result = await db.execute(select(ClienteDB).where(ClienteDB.id.in_(cliente_ids)))
        clientes = {cliente.id: cliente for cliente in result.scalars().all()}

    itens_por_comanda = {comanda_id: [] for comanda_id in comanda_ids}
    itens_query = (
        select(ComandaProdutoDB, ProdutoDB, FuncionarioDB)
        .outerjoin(ProdutoDB, ComandaProdutoDB.produto_id == ProdutoDB.id)
        .outerjoin(FuncionarioDB, ComandaProdutoDB.funcionario_id == FuncionarioDB.id)
        .where(ComandaProdutoDB.comanda_id.in_(comanda_ids))
    )
    result = await db.execute(itens_query)

    for comanda_produto, produto, funcionario in result.all():
        valor_item = _decimal(comanda_produto.quantidade) * _decimal(comanda_produto.valor_unitario)
        itens_por_comanda[comanda_produto.comanda_id].append(
            CaixaProdutoComandaResponse(
                id=comanda_produto.id,
                comanda_id=comanda_produto.comanda_id,
                produto_id=comanda_produto.produto_id,
                produto=_produto_response(produto),
                funcionario_id=comanda_produto.funcionario_id,
                funcionario=_funcionario_response(funcionario),
                quantidade=comanda_produto.quantidade,
                valor_unitario=_float(comanda_produto.valor_unitario),
                valor_total=_float(valor_item)
            )
        )

    respostas = []
    valor_total = Decimal("0.00")
    for comanda in comandas:
        produtos = itens_por_comanda.get(comanda.id, [])
        valor_comanda = sum((_decimal(produto.valor_total) for produto in produtos), Decimal("0.00"))
        valor_total += valor_comanda
        respostas.append(
            CaixaComandaDetalheResponse(
                id=comanda.id,
                comanda=comanda.comanda,
                data_hora=comanda.data_hora,
                status=comanda.status,
                funcionario_id=comanda.funcionario_id,
                funcionario=_funcionario_response(funcionarios.get(comanda.funcionario_id)),
                cliente_id=comanda.cliente_id,
                cliente=_cliente_response(clientes.get(comanda.cliente_id)),
                produtos=produtos,
                valor_total=_float(valor_comanda)
            )
        )

    return CaixaResumoResponse(
        comandas=respostas,
        quantidade_comandas=len(respostas),
        valor_total=_float(valor_total)
    )


async def _montar_recebimento_response(
    db: AsyncSession,
    recebimento: RecebimentoDB,
    comprovante: bool = False
):
    funcionario = None
    if recebimento.funcionario_id:
        result = await db.execute(select(FuncionarioDB).where(FuncionarioDB.id == recebimento.funcionario_id))
        funcionario = result.scalar_one_or_none()

    cliente = None
    if recebimento.cliente_id:
        result = await db.execute(select(ClienteDB).where(ClienteDB.id == recebimento.cliente_id))
        cliente = result.scalar_one_or_none()

    result = await db.execute(
        select(RecebimentoComandaDB)
        .where(RecebimentoComandaDB.recebimento_id == recebimento.id)
    )
    recebimento_comandas = result.scalars().all()
    comanda_ids = [item.comanda_id for item in recebimento_comandas]

    comandas = []
    if comanda_ids:
        result = await db.execute(select(ComandaDB).where(ComandaDB.id.in_(comanda_ids)))
        comandas = result.scalars().all()

    resumo = await _montar_resumo_comandas(db, comandas)
    detalhes_por_id = {comanda.id: comanda for comanda in resumo.comandas}
    associacoes_por_id = {item.comanda_id: item for item in recebimento_comandas}

    comandas_response = []
    for detalhe in resumo.comandas:
        associacao = associacoes_por_id[detalhe.id]
        comandas_response.append(
            RecebimentoComandaResponse(
                comanda_id=detalhe.id,
                comanda=detalhe.comanda,
                valor_comanda=_float(associacao.valor_comanda),
                detalhe=detalhes_por_id[detalhe.id]
            )
        )

    response_data = dict(
        id=recebimento.id,
        data_hora=recebimento.data_hora,
        funcionario_id=recebimento.funcionario_id,
        funcionario=_funcionario_response(funcionario),
        cliente_id=recebimento.cliente_id,
        cliente=_cliente_response(cliente),
        valor_total=_float(recebimento.valor_total),
        desconto=_float(recebimento.desconto),
        acrescimo=_float(recebimento.acrescimo),
        valor_final=_float(recebimento.valor_final),
        observacao=recebimento.observacao,
        comandas=comandas_response
    )

    if comprovante:
        return ComprovantePagamentoResponse(**response_data)

    return RecebimentoResponse(**response_data)


@router.get("/caixa/dashboard", response_model=CaixaResumoResponse, tags=["Caixa"], status_code=status.HTTP_200_OK)
@limiter.limit(get_rate_limit("moderate"))
async def get_caixa_dashboard(
    request: Request,
    skip: int = Query(0, ge=0, description="Número de registros para pular"),
    limit: int = Query(100, ge=1, le=1000, description="Número máximo de registros"),
    db: AsyncSession = Depends(get_async_db),
    current_user: FuncionarioAuth = Depends(require_group([1, 3]))
):
    try:
        result = await db.execute(
            select(ComandaDB)
            .where(ComandaDB.status == 0)
            .order_by(ComandaDB.data_hora)
            .offset(skip)
            .limit(limit)
        )
        comandas = result.scalars().all()
        return await _montar_resumo_comandas(db, comandas)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao carregar dashboard do caixa: {str(e)}"
        )


@router.post("/caixa/comandas/selecionar", response_model=CaixaResumoResponse, tags=["Caixa"], status_code=status.HTTP_200_OK)
@limiter.limit(get_rate_limit("moderate"))
async def selecionar_comandas_caixa(
    selecao: CaixaSelecaoComandasRequest,
    request: Request,
    db: AsyncSession = Depends(get_async_db),
    current_user: FuncionarioAuth = Depends(require_group([1, 3]))
):
    try:
        comandas = await _buscar_comandas_por_selecao(
            db,
            comanda_ids=selecao.comanda_ids,
            numeros_comandas=selecao.numeros_comandas
        )
        return await _montar_resumo_comandas(db, comandas)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao selecionar comandas: {str(e)}"
        )


@router.get("/recebimento/", response_model=List[RecebimentoResponse], tags=["Recebimento"], status_code=status.HTTP_200_OK)
@limiter.limit(get_rate_limit("moderate"))
async def get_recebimentos(
    request: Request,
    skip: int = Query(0, ge=0, description="Número de registros para pular"),
    limit: int = Query(100, ge=1, le=1000, description="Número máximo de registros"),
    id: Optional[int] = Query(None, description="Filtrar por ID"),
    funcionario_id: Optional[int] = Query(None, description="Filtrar por funcionário responsável"),
    cliente_id: Optional[int] = Query(None, description="Filtrar por cliente"),
    data_inicio: Optional[str] = Query(None, description="Filtrar por data inicial"),
    data_fim: Optional[str] = Query(None, description="Filtrar por data final"),
    db: AsyncSession = Depends(get_async_db),
    current_user: FuncionarioAuth = Depends(require_group([1, 3]))
):
    try:
        query = select(RecebimentoDB)
        filtros = []

        if id is not None:
            filtros.append(RecebimentoDB.id == id)
        if funcionario_id is not None:
            filtros.append(RecebimentoDB.funcionario_id == funcionario_id)
        if cliente_id is not None:
            filtros.append(RecebimentoDB.cliente_id == cliente_id)

        inicio = _parse_data(data_inicio, "data_inicio")
        fim = _parse_data(data_fim, "data_fim", fim_do_dia=True)
        if inicio:
            filtros.append(RecebimentoDB.data_hora >= inicio)
        if fim:
            filtros.append(RecebimentoDB.data_hora <= fim)

        if filtros:
            query = query.where(*filtros)

        result = await db.execute(
            query.order_by(RecebimentoDB.data_hora.desc())
            .offset(skip)
            .limit(limit)
        )
        recebimentos = result.scalars().all()
        return [await _montar_recebimento_response(db, recebimento) for recebimento in recebimentos]
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao buscar recebimentos: {str(e)}"
        )


@router.get("/recebimento/{id}", response_model=RecebimentoResponse, tags=["Recebimento"], status_code=status.HTTP_200_OK)
@limiter.limit(get_rate_limit("moderate"))
async def get_recebimento(
    id: int,
    request: Request,
    db: AsyncSession = Depends(get_async_db),
    current_user: FuncionarioAuth = Depends(require_group([1, 3]))
):
    try:
        result = await db.execute(select(RecebimentoDB).where(RecebimentoDB.id == id))
        recebimento = result.scalar_one_or_none()
        if not recebimento:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recebimento não encontrado")

        return await _montar_recebimento_response(db, recebimento)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao buscar recebimento: {str(e)}"
        )


@router.post("/recebimento/", response_model=RecebimentoResponse, tags=["Recebimento"], status_code=status.HTTP_201_CREATED)
@limiter.limit(get_rate_limit("restrictive"))
async def post_recebimento(
    recebimento_data: RecebimentoCreate,
    request: Request,
    db: AsyncSession = Depends(get_async_db),
    current_user: FuncionarioAuth = Depends(require_group([1, 3]))
):
    try:
        cliente = await _buscar_cliente(db, recebimento_data.cliente_id)
        comandas = await _buscar_comandas_por_selecao(
            db,
            comanda_ids=recebimento_data.comanda_ids,
            numeros_comandas=recebimento_data.numeros_comandas
        )

        comandas_fechadas = [comanda.comanda for comanda in comandas if comanda.status != 0]
        if comandas_fechadas:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Apenas comandas abertas podem ser recebidas. Comandas inválidas: {comandas_fechadas}"
            )

        resumo = await _montar_resumo_comandas(db, comandas)
        valor_total = _decimal(resumo.valor_total)
        desconto = _decimal(recebimento_data.desconto)
        acrescimo = _decimal(recebimento_data.acrescimo)
        valor_final = valor_total - desconto + acrescimo
        if valor_final < 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Valor final não pode ser negativo"
            )

        cliente_id = recebimento_data.cliente_id
        if cliente_id is None:
            clientes_das_comandas = {comanda.cliente_id for comanda in comandas if comanda.cliente_id}
            if len(clientes_das_comandas) == 1:
                cliente_id = clientes_das_comandas.pop()

        novo_recebimento = RecebimentoDB(
            data_hora=datetime.now(),
            funcionario_id=current_user.id,
            cliente_id=cliente_id,
            valor_total=valor_total,
            desconto=desconto,
            acrescimo=acrescimo,
            valor_final=valor_final,
            observacao=recebimento_data.observacao
        )
        db.add(novo_recebimento)
        await db.flush()

        detalhes_por_id = {comanda.id: comanda for comanda in resumo.comandas}
        for comanda in comandas:
            comanda.status = 1
            comanda.funcionario_id = current_user.id
            if recebimento_data.cliente_id is not None:
                comanda.cliente_id = cliente.id if cliente else None

            db.add(
                RecebimentoComandaDB(
                    recebimento_id=novo_recebimento.id,
                    comanda_id=comanda.id,
                    valor_comanda=_decimal(detalhes_por_id[comanda.id].valor_total)
                )
            )

        await db.commit()
        await db.refresh(novo_recebimento)

        await AuditoriaService.registrar_acao_async(
            db=db,
            funcionario_id=current_user.id,
            acao="CREATE",
            recurso="RECEBIMENTO",
            recurso_id=novo_recebimento.id,
            dados_novos={
                "id": novo_recebimento.id,
                "comanda_ids": [comanda.id for comanda in comandas],
                "valor_total": str(valor_total),
                "desconto": str(desconto),
                "acrescimo": str(acrescimo),
                "valor_final": str(valor_final)
            },
            request=request
        )

        return await _montar_recebimento_response(db, novo_recebimento)
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao registrar recebimento: {str(e)}"
        )


@router.put("/recebimento/{id}", response_model=RecebimentoResponse, tags=["Recebimento"], status_code=status.HTTP_200_OK)
@limiter.limit(get_rate_limit("restrictive"))
async def put_recebimento(
    id: int,
    recebimento_data: RecebimentoUpdate,
    request: Request,
    db: AsyncSession = Depends(get_async_db),
    current_user: FuncionarioAuth = Depends(require_group([1]))
):
    try:
        result = await db.execute(select(RecebimentoDB).where(RecebimentoDB.id == id))
        recebimento = result.scalar_one_or_none()
        if not recebimento:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recebimento não encontrado")

        dados_antigos = {
            "id": recebimento.id,
            "cliente_id": recebimento.cliente_id,
            "desconto": str(recebimento.desconto),
            "acrescimo": str(recebimento.acrescimo),
            "valor_final": str(recebimento.valor_final),
            "observacao": recebimento.observacao
        }
        update_data = recebimento_data.model_dump(exclude_unset=True)

        if "cliente_id" in update_data:
            cliente = await _buscar_cliente(db, recebimento_data.cliente_id)
            recebimento.cliente_id = recebimento_data.cliente_id

            result = await db.execute(
                select(RecebimentoComandaDB)
                .where(RecebimentoComandaDB.recebimento_id == recebimento.id)
            )
            associacoes = result.scalars().all()
            comanda_ids = [associacao.comanda_id for associacao in associacoes]
            if comanda_ids:
                result = await db.execute(select(ComandaDB).where(ComandaDB.id.in_(comanda_ids)))
                for comanda in result.scalars().all():
                    comanda.cliente_id = cliente.id if cliente else None

        if "desconto" in update_data:
            recebimento.desconto = _decimal(recebimento_data.desconto)
        if "acrescimo" in update_data:
            recebimento.acrescimo = _decimal(recebimento_data.acrescimo)
        if "observacao" in update_data:
            recebimento.observacao = recebimento_data.observacao

        recebimento.valor_final = _decimal(recebimento.valor_total) - _decimal(recebimento.desconto) + _decimal(recebimento.acrescimo)
        if recebimento.valor_final < 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Valor final não pode ser negativo"
            )

        await db.commit()
        await db.refresh(recebimento)

        await AuditoriaService.registrar_acao_async(
            db=db,
            funcionario_id=current_user.id,
            acao="UPDATE",
            recurso="RECEBIMENTO",
            recurso_id=recebimento.id,
            dados_antigos=dados_antigos,
            dados_novos={
                "cliente_id": recebimento.cliente_id,
                "desconto": str(recebimento.desconto),
                "acrescimo": str(recebimento.acrescimo),
                "valor_final": str(recebimento.valor_final),
                "observacao": recebimento.observacao
            },
            request=request
        )

        return await _montar_recebimento_response(db, recebimento)
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao atualizar recebimento: {str(e)}"
        )


@router.delete("/recebimento/{id}", status_code=status.HTTP_204_NO_CONTENT, tags=["Recebimento"], summary="Remover recebimento")
@limiter.limit(get_rate_limit("critical"))
async def delete_recebimento(
    id: int,
    request: Request,
    db: AsyncSession = Depends(get_async_db),
    current_user: FuncionarioAuth = Depends(require_group([1]))
):
    try:
        result = await db.execute(select(RecebimentoDB).where(RecebimentoDB.id == id))
        recebimento = result.scalar_one_or_none()
        if not recebimento:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recebimento não encontrado")

        result = await db.execute(
            select(RecebimentoComandaDB)
            .where(RecebimentoComandaDB.recebimento_id == recebimento.id)
        )
        associacoes = result.scalars().all()
        comanda_ids = [associacao.comanda_id for associacao in associacoes]
        dados_antigos = {
            "id": recebimento.id,
            "comanda_ids": comanda_ids,
            "valor_final": str(recebimento.valor_final)
        }

        if comanda_ids:
            result = await db.execute(select(ComandaDB).where(ComandaDB.id.in_(comanda_ids)))
            for comanda in result.scalars().all():
                comanda.status = 0

        for associacao in associacoes:
            await db.delete(associacao)

        await db.delete(recebimento)
        await db.commit()

        await AuditoriaService.registrar_acao_async(
            db=db,
            funcionario_id=current_user.id,
            acao="DELETE",
            recurso="RECEBIMENTO",
            recurso_id=id,
            dados_antigos=dados_antigos,
            request=request
        )

        return None
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao deletar recebimento: {str(e)}"
        )


@router.get("/recebimento/{id}/comprovante", response_model=ComprovantePagamentoResponse, tags=["Recebimento"], status_code=status.HTTP_200_OK)
@limiter.limit(get_rate_limit("moderate"))
async def get_comprovante_recebimento(
    id: int,
    request: Request,
    db: AsyncSession = Depends(get_async_db),
    current_user: FuncionarioAuth = Depends(require_group([1, 3]))
):
    try:
        result = await db.execute(select(RecebimentoDB).where(RecebimentoDB.id == id))
        recebimento = result.scalar_one_or_none()
        if not recebimento:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recebimento não encontrado")

        return await _montar_recebimento_response(db, recebimento, comprovante=True)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao gerar comprovante: {str(e)}"
        )
