"""Finds files that fail together for one common cause, so people see one problem, not many.
Files belong together when they share the source (or, for push, the destination), the stage and the cause."""


def find_groups(files, problems, at_least=3):
    found = {}
    for f in files:
        if f["status"] in problems and f["status"] != "unknown":
            place = "destination" if f["stage"] == "push" else "source"
            found.setdefault((place, f[place], f["status"], f["stage"], f["cause"]), []).append(f)
    out = []
    for (place, name, status, stage, cause), mine in found.items():
        if len(mine) < at_least:
            continue
        total = sum(f[place] == name for f in files)
        errors = sorted({f["error"] for f in mine if f.get("error")})
        evidence = [f"{len(mine)} of {total} files {'from' if place == 'source' else 'to'} {name} have the same problem at {stage}"]
        if len(errors) == 1:
            evidence.append(f"All show the same error: {errors[0]}")
        evidence.append(f"The first of them was due at {min(f['due'] for f in mine)}")
        others = [f for f in files if f[place] != name]
        same = sorted({f[place] for f in others if f["status"] == status and f["stage"] == stage and f["cause"] == cause})
        if same:
            evidence.append(f"The same problem is also at: {', '.join(same)}")
        elif others:
            evidence.append(f"No other {place} has this problem")
        gid = f"group:{name}:{stage}:{cause}"
        for f in mine:
            f["group"] = gid
        out.append({"id": gid, "place": place, "name": name, "status": status, "stage": stage, "cause": cause, "count": len(mine), "total": total,
                    "files": [f["file"] for f in mine], "sources": sorted({f["source"] for f in mine}), "owner": mine[0]["owner"], "source": mine[0]["source"], "destination": mine[0]["destination"], "evidence": evidence})
    return out
