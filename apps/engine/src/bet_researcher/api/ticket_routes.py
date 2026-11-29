"""HTTP boundary for reading a pasted or screenshot bet ticket."""

from fastapi import APIRouter, HTTPException, Request, status

from bet_researcher.api.schemas import TicketReadRequest, TicketReadResponse
from bet_researcher.integrations.gemini_types import GeminiGateway
from bet_researcher.services.ticket_reader import (
    InvalidTicketError,
    TicketReaderUnavailableError,
    TicketUnreadableError,
    read_ticket,
)

router = APIRouter(prefix="/v1/tickets", tags=["tickets"])


@router.post("/read", response_model=TicketReadResponse)
async def read_bet_ticket(payload: TicketReadRequest, request: Request) -> TicketReadResponse:
    gateway: GeminiGateway | None = getattr(request.app.state, "ticket_gateway", None)
    try:
        reading = await read_ticket(gateway, payload.to_domain())
    except TicketReaderUnavailableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    except (InvalidTicketError, TicketUnreadableError) as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error
    return TicketReadResponse.from_domain(reading)
