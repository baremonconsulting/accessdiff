"""Provision and exercise the Baremon Access Regression synthetic Snowflake lab."""

import argparse
import logging
import os
import sys
from pathlib import Path

from examples.lab import database, run
from examples.lab.config import READER_TYPES, Config, LabError, bootstrap_sql


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("bootstrap", "fingerprint", "cleanup-plan"):
        command = commands.add_parser(name)
        command.add_argument("config", type=Path)
    commands.add_parser("verify")
    setup = commands.add_parser("prepare")
    setup.add_argument("output", type=Path)
    policy = commands.add_parser("policy")
    policy.add_argument("phase", choices=database.PHASES)
    policy.add_argument("prepared", type=Path)
    policy.add_argument("output", type=Path)
    collect = commands.add_parser("collect")
    collect.add_argument("phase", choices=database.PHASES)
    collect.add_argument("profile", choices=READER_TYPES)
    collect.add_argument("policy", type=Path)
    collect.add_argument("directory", type=Path)
    assemble = commands.add_parser("assemble")
    assemble.add_argument("phase", choices=database.PHASES)
    assemble.add_argument("policy", type=Path)
    assemble.add_argument("incoming", type=Path)
    assemble.add_argument("directory", type=Path)
    persist = commands.add_parser("persist")
    persist.add_argument("phase", choices=database.PHASES)
    persist.add_argument("directory", type=Path)
    persist.add_argument("output", type=Path)
    readback = commands.add_parser("readback")
    readback.add_argument("incoming", type=Path)
    readback.add_argument("output", type=Path)
    cleanup = commands.add_parser("cleanup")
    cleanup.add_argument("readback", type=Path)
    cleanup.add_argument("output", type=Path)
    verify_prepared = commands.add_parser("verify-prepared-cleanup")
    verify_prepared.add_argument("metadata", type=Path)
    verify_prepared.add_argument("prepared", type=Path)
    verify_prepared.add_argument("output", type=Path)
    cleanup_prepared = commands.add_parser("cleanup-prepared")
    cleanup_prepared.add_argument("proof", type=Path)
    cleanup_prepared.add_argument("prepared", type=Path)
    cleanup_prepared.add_argument("output", type=Path)
    commands.add_parser("restore")

    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        if args.command in {"bootstrap", "fingerprint", "cleanup-plan"}:
            config = Config.load(args.config.read_text(encoding="utf-8"))
            if args.command == "bootstrap":
                print(bootstrap_sql(config), end="")
            elif args.command == "fingerprint":
                print(config.fingerprint)
            else:
                print(
                    f"Account {config.account}, primary role {config.roles['owner']}."
                )
                print(
                    "Planned objects in dependency order, subject to the live ownership and evidence checks."
                )
                for obj in database.OBJECTS:
                    print(f"{obj.kind} {obj.path(config)}{obj.argument_list()}")
            return 0

        current = run.Run.from_env()
        prior = os.environ.get("LAB_RECOVERY_RUN")
        revision = os.environ.get("LAB_RECOVERY_REVISION") or None
        if args.command in {"verify-prepared-cleanup", "cleanup-prepared"}:
            run.require(
                prior and revision, "Specify the original run ID and source SHA"
            )
            original = current.prior(prior, revision)
            config = current.load_config()
            if args.command == "verify-prepared-cleanup":
                proof = run.verify_prepared_recovery(
                    original, current, config, args.metadata, args.prepared
                )
                run.write_json(args.output, proof)
            else:
                foreign = run.prepared_recovery_foreign(
                    original, current, args.proof, args.prepared
                )
                with database.session(config, "owner", current.tag(args.command)) as (
                    cursor,
                    server,
                ):
                    removed = database.remove(
                        cursor,
                        config,
                        original.marker,
                        foreign,
                        require_empty_store=True,
                    )
                    run.write_json(
                        args.output,
                        original.receipt(
                            "prepared-cleanup",
                            foreign_control=foreign,
                            removed=removed,
                            runtime=run.metadata(server),
                            recovery_run_id=current.number,
                            recovery_source_revision=current.revision,
                        ),
                    )
            print(f"Lab {args.command} completed.")
            return 0

        if prior:
            run.require(
                args.command in {"verify", "restore", "cleanup"},
                "Unsupported recovery operation",
            )
            run.require(
                revision is None or args.command == "verify",
                "Restore and cleanup use the approved source SHA",
            )
            current = current.prior(prior, revision)
        else:
            run.require(
                revision is None,
                "An original source SHA requires an original run ID",
            )
        if args.command == "verify":
            return 0
        if args.command == "assemble":
            run.assemble(
                run.Phase(current, args.phase),
                args.policy,
                args.incoming,
                args.directory,
            )
            return 0

        config = current.load_config()
        if args.command == "collect":
            run.collect(
                run.Phase(current, args.phase),
                config,
                args.profile,
                args.policy,
                args.directory,
            )
        elif args.command == "persist":
            run.persist(
                run.Phase(current, args.phase), config, args.directory, args.output
            )
        elif args.command == "readback":
            run.readback(current, config, args.incoming, args.output)
        else:
            tag = args.phase if args.command == "policy" else args.command
            with database.session(config, "owner", current.tag(tag)) as (
                cursor,
                server,
            ):
                if args.command == "prepare":
                    foreign = database.prepare(cursor, config, current.marker)
                    run.write_json(
                        args.output,
                        current.receipt(
                            "prepared",
                            foreign_control=foreign,
                            runtime=run.metadata(server),
                        ),
                    )
                elif args.command == "policy":
                    foreign = run.prepared_foreign(current, args.prepared)
                    database.apply_phase(
                        cursor, config, current.marker, args.phase, foreign
                    )
                    phase = run.Phase(current, args.phase)
                    run.write_json(
                        args.output,
                        phase.receipt(
                            "policy",
                            foreign_control=foreign,
                            runtime=run.metadata(server),
                            policy_body_sha256=run.policy_hashes(phase, config),
                            inputs_sha256=run.fixture_inputs(),
                        ),
                    )
                elif args.command == "restore":
                    database.restore(cursor, config, current.marker)
                else:
                    foreign = run.cleanup_foreign(current, args.readback)
                    removed = database.remove(cursor, config, current.marker, foreign)
                    run.write_json(
                        args.output,
                        current.receipt(
                            "cleanup",
                            foreign_control=foreign,
                            removed=removed,
                            runtime=run.metadata(server),
                        ),
                    )
        print(f"Lab {args.command} completed.")
        return 0
    except LabError as error:
        print(f"ERROR {args.command} — {error}", file=sys.stderr)
        return 2
    except Exception as error:
        # Keep provider details out of public CI. Query tags identify sessions in restricted history.
        errno = getattr(error, "errno", None)
        code = f" ({errno})" if type(errno) is int and 0 < errno <= 999999 else ""
        print(f"ERROR {args.command} — lab operation failed{code}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
