"""Portable names for production files and directories."""
import re


def order_name(name):
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "Заказ"
    if re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]",
                    clean.partition(".")[0].rstrip(), re.IGNORECASE):
        clean = "_" + clean
    # Reserve room for a numbered sibling directory, also on UTF-8 filesystems.
    return clean[:200].encode()[:230].decode(errors="ignore").rstrip(" .")


def export_name(order, document):
    """Keep the distinguishing document and sheet numbers even for long orders."""
    title = document[0].lower() + document[1:]
    suffix = " - " + title
    prefix = order_name(order)
    budget = min(235-len(suffix.encode()), 215-len(suffix))
    return prefix.encode()[:budget].decode(errors="ignore").rstrip(" .") + suffix
