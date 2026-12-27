"""Local simulated paper-trading engine with A-share T+1 and risk controls.

Never connects to any broker or executes real trades. Every order (both filled
and rejected) is persisted in DuckDB for auditability.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

import duckdb

_QUANT_MONEY = Decimal("0.01")
_QUANT_PCT = Decimal("0.0001")
_DEFAULT_COMMISSION_RATE = Decimal("0.0003")
_DEFAULT_MIN_COMMISSION = Decimal("5.00")
_DEFAULT_STAMP_TAX_RATE = Decimal("0.0005")
_DEFAULT_TRANSFER_FEE_RATE = Decimal("0.00001")


@dataclass(frozen=True, slots=True)
class PaperAccount:
    account_id: str
    name: str
    initial_cash: Decimal
    cash: Decimal
    realized_pnl_total: Decimal
    total_fees_paid: Decimal
    max_single_position_pct: Decimal
    max_total_exposure_pct: Decimal
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class PaperPositionSummary:
    instrument_id: str
    quantity: int
    avg_cost: Decimal
    market_price: Decimal
    price_source: str
    market_value: Decimal
    unrealized_pnl: Decimal
    unrealized_pnl_pct: Decimal | None
    weight_pct: Decimal | None
    last_buy_date: date | None


@dataclass(frozen=True, slots=True)
class PaperOrder:
    order_id: str
    account_id: str
    trade_date: date
    instrument_id: str
    side: str
    quantity: int
    price: Decimal
    status: str
    reason: str | None
    gross_notional: Decimal
    commission: Decimal
    stamp_tax: Decimal
    transfer_fee: Decimal
    total_fees: Decimal
    realized_pnl: Decimal | None
    strategy_ref: str | None
    notes: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class PaperAccountSummary:
    account: PaperAccount
    market_value: Decimal
    total_equity: Decimal
    total_return_pct: Decimal | None
    exposure_pct: Decimal | None
    filled_orders: int
    rejected_orders: int
    positions: tuple[PaperPositionSummary, ...]
    warnings: tuple[str, ...]


def _money(value: Decimal) -> Decimal:
    return value.quantize(_QUANT_MONEY, rounding=ROUND_HALF_UP)


def _row_to_account(row: tuple) -> PaperAccount:
    return PaperAccount(
        account_id=str(row[0]),
        name=str(row[1]),
        initial_cash=Decimal(str(row[2])),
        cash=Decimal(str(row[3])),
        realized_pnl_total=Decimal(str(row[4])),
        total_fees_paid=Decimal(str(row[5])),
        max_single_position_pct=Decimal(str(row[6])),
        max_total_exposure_pct=Decimal(str(row[7])),
        created_at=row[8],
        updated_at=row[9],
    )


def _row_to_order(row: tuple) -> PaperOrder:
    return PaperOrder(
        order_id=str(row[0]),
        account_id=str(row[1]),
        trade_date=row[2],
        instrument_id=str(row[3]),
        side=str(row[4]),
        quantity=int(row[5]),
        price=Decimal(str(row[6])),
        status=str(row[7]),
        reason=None if row[8] is None else str(row[8]),
        gross_notional=Decimal(str(row[9])),
        commission=Decimal(str(row[10])),
        stamp_tax=Decimal(str(row[11])),
        transfer_fee=Decimal(str(row[12])),
        total_fees=Decimal(str(row[13])),
        realized_pnl=None if row[14] is None else Decimal(str(row[14])),
        strategy_ref=None if row[15] is None else str(row[15]),
        notes=None if row[16] is None else str(row[16]),
        created_at=row[17],
    )


def create_paper_account(
    connection: duckdb.DuckDBPyConnection,
    *,
    name: str,
    initial_cash: Decimal = Decimal("1000000"),
    max_single_position_pct: Decimal = Decimal("0.25"),
    max_total_exposure_pct: Decimal = Decimal("0.90"),
) -> PaperAccount:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("account name cannot be empty")
    if initial_cash <= 0:
        raise ValueError("initial_cash must be positive")
    if not Decimal("0") < max_single_position_pct <= Decimal("1"):
        raise ValueError("max_single_position_pct must be in (0, 1]")
    if not Decimal("0") < max_total_exposure_pct <= Decimal("1"):
        raise ValueError("max_total_exposure_pct must be in (0, 1]")
    account_id = uuid.uuid4().hex[:12]
    cash = _money(initial_cash)
    connection.execute(
        """
        INSERT INTO paper_accounts (
            account_id, name, initial_cash, cash,
            max_single_position_pct, max_total_exposure_pct
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        [
            account_id,
            clean_name,
            cash,
            cash,
            max_single_position_pct.quantize(_QUANT_PCT, rounding=ROUND_HALF_UP),
            max_total_exposure_pct.quantize(_QUANT_PCT, rounding=ROUND_HALF_UP),
        ],
    )
    row = connection.execute(
        """
        SELECT account_id, name, initial_cash, cash, realized_pnl_total,
               total_fees_paid, max_single_position_pct, max_total_exposure_pct,
               created_at, updated_at
        FROM paper_accounts WHERE account_id = ?
        """,
        [account_id],
    ).fetchone()
    return _row_to_account(row)


def list_paper_accounts(connection: duckdb.DuckDBPyConnection) -> tuple[PaperAccount, ...]:
    rows = connection.execute(
        """
        SELECT account_id, name, initial_cash, cash, realized_pnl_total,
               total_fees_paid, max_single_position_pct, max_total_exposure_pct,
               created_at, updated_at
        FROM paper_accounts
        ORDER BY created_at DESC
        """
    ).fetchall()
    return tuple(_row_to_account(row) for row in rows)


def _latest_market_price(
    connection: duckdb.DuckDBPyConnection, instrument_id: str
) -> Decimal | None:
    row = connection.execute(
        """
        SELECT close FROM daily_bars
        WHERE instrument_id = ?
        ORDER BY trade_date DESC
        LIMIT 1
        """,
        [instrument_id],
    ).fetchone()
    return None if row is None else Decimal(str(row[0]))


def _compute_fees(
    *,
    gross: Decimal,
    side: str,
    commission_rate: Decimal = _DEFAULT_COMMISSION_RATE,
    minimum_commission: Decimal = _DEFAULT_MIN_COMMISSION,
    stamp_tax_rate: Decimal = _DEFAULT_STAMP_TAX_RATE,
    transfer_fee_rate: Decimal = _DEFAULT_TRANSFER_FEE_RATE,
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    commission = max(_money(gross * commission_rate), _money(minimum_commission))
    stamp_tax = _money(gross * stamp_tax_rate) if side == "sell" else Decimal("0.00")
    transfer_fee = _money(gross * transfer_fee_rate)
    total = commission + stamp_tax + transfer_fee
    return commission, stamp_tax, transfer_fee, total


def _record_order(
    connection: duckdb.DuckDBPyConnection,
    *,
    account_id: str,
    trade_date: date,
    instrument_id: str,
    side: str,
    quantity: int,
    price: Decimal,
    status: str,
    reason: str | None,
    gross: Decimal,
    commission: Decimal,
    stamp_tax: Decimal,
    transfer_fee: Decimal,
    total_fees: Decimal,
    realized_pnl: Decimal | None,
    strategy_ref: str | None,
    notes: str | None,
) -> PaperOrder:
    order_id = uuid.uuid4().hex[:14]
    connection.execute(
        """
        INSERT INTO paper_orders (
            order_id, account_id, trade_date, instrument_id, side, quantity, price,
            status, reason, gross_notional, commission, stamp_tax, transfer_fee,
            total_fees, realized_pnl, strategy_ref, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            order_id,
            account_id,
            trade_date,
            instrument_id,
            side,
            quantity,
            price,
            status,
            reason,
            gross,
            commission,
            stamp_tax,
            transfer_fee,
            total_fees,
            realized_pnl,
            strategy_ref,
            notes,
        ],
    )
    row = connection.execute(
        """
        SELECT order_id, account_id, trade_date, instrument_id, side, quantity, price,
               status, reason, gross_notional, commission, stamp_tax, transfer_fee,
               total_fees, realized_pnl, strategy_ref, notes, created_at
        FROM paper_orders WHERE order_id = ?
        """,
        [order_id],
    ).fetchone()
    return _row_to_order(row)


def submit_paper_order(
    connection: duckdb.DuckDBPyConnection,
    *,
    account_id: str,
    trade_date: date,
    instrument_id: str,
    side: str,
    quantity: int,
    price: Decimal,
    strategy_ref: str | None = None,
    notes: str | None = None,
) -> PaperOrder:
    """Validate and execute a simulated A-share order with T+1 and exposure guards."""
    clean_inst = instrument_id.strip().upper()
    clean_side = side.strip().lower()
    if not clean_inst:
        raise ValueError("instrument_id cannot be empty")
    if clean_side not in {"buy", "sell"}:
        raise ValueError("side must be 'buy' or 'sell'")
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    if price <= 0:
        raise ValueError("price must be positive")

    clean_ref = strategy_ref.strip() if strategy_ref and strategy_ref.strip() else None
    clean_notes = notes.strip() if notes and notes.strip() else None
    gross = _money(price * Decimal(quantity))

    connection.execute("BEGIN TRANSACTION")
    try:
        acc_row = connection.execute(
            """
            SELECT account_id, name, initial_cash, cash, realized_pnl_total,
                   total_fees_paid, max_single_position_pct, max_total_exposure_pct,
                   created_at, updated_at
            FROM paper_accounts WHERE account_id = ?
            """,
            [account_id],
        ).fetchone()
        if acc_row is None:
            raise LookupError(f"paper account not found: {account_id}")
        account = _row_to_account(acc_row)

        pos_row = connection.execute(
            """
            SELECT quantity, avg_cost, last_buy_date
            FROM paper_positions
            WHERE account_id = ? AND instrument_id = ?
            """,
            [account_id, clean_inst],
        ).fetchone()
        cur_qty = int(pos_row[0]) if pos_row else 0
        cur_avg_cost = Decimal(str(pos_row[1])) if pos_row else Decimal("0")
        last_buy_date: date | None = pos_row[2] if pos_row else None

        def _reject(reason: str) -> PaperOrder:
            order = _record_order(
                connection,
                account_id=account_id,
                trade_date=trade_date,
                instrument_id=clean_inst,
                side=clean_side,
                quantity=quantity,
                price=price,
                status="rejected",
                reason=reason,
                gross=gross,
                commission=Decimal("0.00"),
                stamp_tax=Decimal("0.00"),
                transfer_fee=Decimal("0.00"),
                total_fees=Decimal("0.00"),
                realized_pnl=None,
                strategy_ref=clean_ref,
                notes=clean_notes,
            )
            connection.execute("COMMIT")
            return order

        if clean_side == "buy":
            if quantity % 100 != 0:
                return _reject("buy_quantity_must_be_multiple_of_100")
            commission, stamp_tax, transfer_fee, total_fees = _compute_fees(
                gross=gross, side="buy"
            )
            required_cash = gross + total_fees
            if account.cash < required_cash:
                return _reject("insufficient_cash")

            other_rows = connection.execute(
                """
                SELECT instrument_id, quantity, avg_cost
                FROM paper_positions
                WHERE account_id = ? AND quantity > 0
                """,
                [account_id],
            ).fetchall()
            other_mv = Decimal("0")
            for o_inst, o_qty, o_cost in other_rows:
                if str(o_inst) == clean_inst:
                    continue
                mkt = _latest_market_price(connection, str(o_inst))
                px = mkt if mkt is not None else Decimal(str(o_cost))
                other_mv += px * Decimal(int(o_qty))

            new_qty = cur_qty + quantity
            new_inst_mv = price * Decimal(new_qty)
            new_cash = account.cash - required_cash
            projected_mv = other_mv + new_inst_mv
            projected_equity = new_cash + projected_mv
            if projected_equity > 0:
                if new_inst_mv / projected_equity > account.max_single_position_pct:
                    return _reject("max_single_position_exceeded")
                if projected_mv / projected_equity > account.max_total_exposure_pct:
                    return _reject("max_total_exposure_exceeded")

            new_avg_cost = (cur_avg_cost * Decimal(cur_qty) + gross + total_fees) / Decimal(new_qty)
            connection.execute(
                """
                INSERT INTO paper_positions (
                    account_id, instrument_id, quantity, avg_cost, last_buy_date, updated_at
                ) VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT (account_id, instrument_id) DO UPDATE SET
                    quantity = excluded.quantity,
                    avg_cost = excluded.avg_cost,
                    last_buy_date = excluded.last_buy_date,
                    updated_at = now()
                """,
                [account_id, clean_inst, new_qty, new_avg_cost, trade_date],
            )
            connection.execute(
                """
                UPDATE paper_accounts
                SET cash = ?, total_fees_paid = total_fees_paid + ?, updated_at = now()
                WHERE account_id = ?
                """,
                [new_cash, total_fees, account_id],
            )
            order = _record_order(
                connection,
                account_id=account_id,
                trade_date=trade_date,
                instrument_id=clean_inst,
                side="buy",
                quantity=quantity,
                price=price,
                status="filled",
                reason=None,
                gross=gross,
                commission=commission,
                stamp_tax=stamp_tax,
                transfer_fee=transfer_fee,
                total_fees=total_fees,
                realized_pnl=None,
                strategy_ref=clean_ref,
                notes=clean_notes,
            )
            connection.execute("COMMIT")
            return order

        # Sell path
        if cur_qty < quantity:
            return _reject("insufficient_position")
        if quantity != cur_qty and quantity % 100 != 0:
            return _reject("partial_sell_must_be_multiple_of_100")
        if last_buy_date is not None and trade_date <= last_buy_date:
            return _reject("t_plus_1_sell_restriction")

        commission, stamp_tax, transfer_fee, total_fees = _compute_fees(
            gross=gross, side="sell"
        )
        proceeds = gross - total_fees
        realized_pnl = _money(proceeds - cur_avg_cost * Decimal(quantity))
        new_qty = cur_qty - quantity
        new_cash = account.cash + proceeds

        if new_qty == 0:
            connection.execute(
                "DELETE FROM paper_positions WHERE account_id = ? AND instrument_id = ?",
                [account_id, clean_inst],
            )
        else:
            connection.execute(
                """
                UPDATE paper_positions
                SET quantity = ?, updated_at = now()
                WHERE account_id = ? AND instrument_id = ?
                """,
                [new_qty, account_id, clean_inst],
            )
        connection.execute(
            """
            UPDATE paper_accounts
            SET cash = ?,
                realized_pnl_total = realized_pnl_total + ?,
                total_fees_paid = total_fees_paid + ?,
                updated_at = now()
            WHERE account_id = ?
            """,
            [new_cash, realized_pnl, total_fees, account_id],
        )
        order = _record_order(
            connection,
            account_id=account_id,
            trade_date=trade_date,
            instrument_id=clean_inst,
            side="sell",
            quantity=quantity,
            price=price,
            status="filled",
            reason=None,
            gross=gross,
            commission=commission,
            stamp_tax=stamp_tax,
            transfer_fee=transfer_fee,
            total_fees=total_fees,
            realized_pnl=realized_pnl,
            strategy_ref=clean_ref,
            notes=clean_notes,
        )
        connection.execute("COMMIT")
        return order
    except Exception:
        connection.execute("ROLLBACK")
        raise


def get_paper_account_summary(
    connection: duckdb.DuckDBPyConnection, account_id: str
) -> PaperAccountSummary:
    acc_row = connection.execute(
        """
        SELECT account_id, name, initial_cash, cash, realized_pnl_total,
               total_fees_paid, max_single_position_pct, max_total_exposure_pct,
               created_at, updated_at
        FROM paper_accounts WHERE account_id = ?
        """,
        [account_id],
    ).fetchone()
    if acc_row is None:
        raise LookupError(f"paper account not found: {account_id}")
    account = _row_to_account(acc_row)

    pos_rows = connection.execute(
        """
        SELECT instrument_id, quantity, avg_cost, last_buy_date
        FROM paper_positions
        WHERE account_id = ? AND quantity > 0
        ORDER BY instrument_id
        """,
        [account_id],
    ).fetchall()

    warnings: list[str] = []
    raw_positions: list[dict[str, object]] = []
    market_value = Decimal("0.00")
    for inst_id, qty, avg_cost_raw, last_buy_date in pos_rows:
        qty_int = int(qty)
        avg_cost = Decimal(str(avg_cost_raw))
        mkt = _latest_market_price(connection, str(inst_id))
        if mkt is not None:
            px = mkt
            px_source = "daily_bars_latest"
        else:
            px = avg_cost
            px_source = "avg_cost_fallback"
            warnings.append(f"market_price_missing_for:{inst_id}")
        mv = _money(px * Decimal(qty_int))
        market_value += mv
        unrealized = _money((px - avg_cost) * Decimal(qty_int))
        unrealized_pct = (
            ((px / avg_cost - Decimal("1")) * Decimal("100")).quantize(
                _QUANT_MONEY, rounding=ROUND_HALF_UP
            )
            if avg_cost > 0
            else None
        )
        raw_positions.append(
            {
                "instrument_id": str(inst_id),
                "quantity": qty_int,
                "avg_cost": avg_cost,
                "market_price": px,
                "price_source": px_source,
                "market_value": mv,
                "unrealized_pnl": unrealized,
                "unrealized_pnl_pct": unrealized_pct,
                "last_buy_date": last_buy_date,
            }
        )

    total_equity = _money(account.cash + market_value)
    total_return_pct = (
        ((total_equity / account.initial_cash - Decimal("1")) * Decimal("100")).quantize(
            _QUANT_MONEY, rounding=ROUND_HALF_UP
        )
        if account.initial_cash > 0
        else None
    )
    exposure_pct = (
        (market_value / total_equity * Decimal("100")).quantize(
            _QUANT_MONEY, rounding=ROUND_HALF_UP
        )
        if total_equity > 0
        else None
    )
    positions = tuple(
        PaperPositionSummary(
            instrument_id=str(item["instrument_id"]),
            quantity=int(item["quantity"]),
            avg_cost=item["avg_cost"],
            market_price=item["market_price"],
            price_source=str(item["price_source"]),
            market_value=item["market_value"],
            unrealized_pnl=item["unrealized_pnl"],
            unrealized_pnl_pct=item["unrealized_pnl_pct"],
            weight_pct=(
                (item["market_value"] / total_equity * Decimal("100")).quantize(
                    _QUANT_MONEY, rounding=ROUND_HALF_UP
                )
                if total_equity > 0
                else None
            ),
            last_buy_date=item["last_buy_date"],
        )
        for item in raw_positions
    )

    counts = connection.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN status = 'filled' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END), 0)
        FROM paper_orders WHERE account_id = ?
        """,
        [account_id],
    ).fetchone()

    return PaperAccountSummary(
        account=account,
        market_value=market_value,
        total_equity=total_equity,
        total_return_pct=total_return_pct,
        exposure_pct=exposure_pct,
        filled_orders=int(counts[0]),
        rejected_orders=int(counts[1]),
        positions=positions,
        warnings=tuple(warnings),
    )


def list_paper_orders(
    connection: duckdb.DuckDBPyConnection,
    account_id: str,
    *,
    limit: int = 100,
) -> tuple[PaperOrder, ...]:
    rows = connection.execute(
        """
        SELECT order_id, account_id, trade_date, instrument_id, side, quantity, price,
               status, reason, gross_notional, commission, stamp_tax, transfer_fee,
               total_fees, realized_pnl, strategy_ref, notes, created_at
        FROM paper_orders
        WHERE account_id = ?
        ORDER BY created_at DESC, order_id DESC
        LIMIT ?
        """,
        [account_id, limit],
    ).fetchall()
    return tuple(_row_to_order(row) for row in rows)
