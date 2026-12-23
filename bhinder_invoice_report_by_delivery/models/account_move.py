from odoo import fields, models

OTHER = "other"
SEVERAL = "several"
SINGLE = "single"


class AccountMove(models.Model):
    _inherit = "account.move"

    def _is_delivery_grouping_active(self):
        self.ensure_one()
        return (
            self.move_type in ("out_invoice", "out_refund")
            and self.company_id.invoice_group_by_delivery
        )

    def _get_delivery_report(self):
        """Data for the grouped invoice PDF, or ``None`` when grouping does not apply.

        Returns a dict with:
          * ``lines``: the lines to print (same set as ``_get_move_lines_to_report``),
            reordered so that the lines of a delivery are together;
          * ``headings``: ``{line.id: group}`` for the first line of each group, where
            ``group`` is ``{"kind", "picking"}`` (``picking`` is empty for other kinds);
          * ``details``: ``{line.id: [(picking, quantity), ...]}`` for lines that were
            shipped in several deliveries.

        User-typed sections and subsections are kept: each one starts a new block and the
        grouping is done inside every block. Notes stay right after the line they follow.
        """
        self.ensure_one()
        if not self._is_delivery_grouping_active():
            return None
        lines = self._get_move_lines_to_report()
        blocks = [[]]
        for line in lines:
            if line.display_type in ("line_section", "line_subsection"):
                blocks.append([line])
            else:
                blocks[-1].append(line)
        ordered = self.env["account.move.line"]
        headings = {}
        details = {}
        for block in blocks:
            # Entries are (key, line, [notes]). Notes before the first product line of a block
            # keep their place at the top of the block.
            head = self.env["account.move.line"]
            entries = []
            for line in block:
                if line.display_type in ("line_section", "line_subsection"):
                    head |= line
                elif line.display_type == "product":
                    key, pickings = self._get_delivery_group_key(line)
                    entries.append([key, line, pickings, self.env["account.move.line"]])
                elif entries:
                    entries[-1][3] |= line
                else:
                    head |= line
            ordered |= head
            groups = {}
            for entry in entries:
                groups.setdefault(entry[0], []).append(entry)
            for key in sorted(groups, key=self._delivery_group_sort_key):
                kind = key[0]
                group_entries = groups[key]
                picking = (
                    group_entries[0][2] if kind == SINGLE else self.env["stock.picking"]
                )
                headings[group_entries[0][1].id] = {"kind": kind, "picking": picking}
                for _key, line, pickings, notes in group_entries:
                    ordered |= line | notes
                    if kind == SEVERAL:
                        details[line.id] = self._get_delivery_quantities(line, pickings)
        return {"lines": ordered, "headings": headings, "details": details}

    def _get_delivery_group_key(self, line):
        """Return ``(group key, pickings)`` of a product line (lines are never split).

        The key is ``(kind, date, name, picking id)``; a line linked to exactly one picking
        is grouped under it, several pickings under "several", none under "other".
        """
        pickings = line.move_line_ids.picking_id
        if len(pickings) == 1:
            return (
                SINGLE,
                pickings.date_done,
                pickings.name or "",
                pickings.id,
            ), pickings
        if pickings:
            return (SEVERAL, False, "", 0), pickings.sorted(
                lambda p: (p.date_done or fields.Datetime.now(), p.name or "", p.id),
            )
        return (OTHER, False, "", 0), pickings

    @staticmethod
    def _delivery_group_sort_key(key):
        rank = {SINGLE: 0, SEVERAL: 1, OTHER: 2}[key[0]]
        return (rank, key[1] or fields.Datetime.now(), key[2], key[3])

    def _get_delivery_quantities(self, line, pickings):
        """``[(picking, quantity)]`` in the line's unit. Deliveries count positive on an
        invoice and returns count negative; on a credit note it is the other way round."""
        self.ensure_one()
        sign = -1.0 if self.move_type == "out_refund" else 1.0
        result = []
        for picking in pickings:
            qty = 0.0
            for move in line.move_line_ids.filtered(
                lambda m, p=picking: m.picking_id == p,
            ):
                move_qty = move.uom_id._compute_quantity(
                    move.quantity,
                    line.product_uom_id,
                )
                qty += -move_qty if move.location_id.usage == "customer" else move_qty
            result.append((picking, sign * qty))
        return result
