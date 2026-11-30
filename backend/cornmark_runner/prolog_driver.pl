% CornMark Prolog driver (ADR 0091).
%
% Control plane for prolog_harness.py inside the sandbox. Invoked as::
%
%   swipl -q -s prolog_driver.pl -g cm_run -t halt
%
% reads one JSON object from stdin describing the job, loads the
% student's .pl sources, performs the requested check, and prints
% exactly one result line on stdout:
%
%   __CORNMARK_RESULT__ <nonce> <json>
%
% <json> is {"ok":true,"result":{"t":"str","v":"<term text>"}} for
% function calls, {"ok":true,"cases":[{"name":..,"status":..},...]}
% for unit tests, or
% {"ok":false,"error":{"type":"...","message":"..."}} on failure.
%
% Every predicate is ``cm_``-prefixed and there is no ``main/1``: the
% driver shares the ``user`` module with student sources, so a
% student-defined ``main/1`` (the CLI convention) or ``run/0`` must
% never collide with driver internals.
%
% Modes:
%   function: {"mode":"function","files":["<abs .pl path>",...],
%              "pred":"name/arity","args":["<term text>",...],
%              "nonce":"..."}
%   unit:     {"mode":"unit","files":[...],"test_file":"<abs path>",
%              "timeout":<seconds>,"nonce":"..."}

:- use_module(library(http/json)).
:- use_module(library(plunit)).


% ---------------------------------------------------------------------------
% entry point (called via -g cm_run)
% ---------------------------------------------------------------------------

cm_run :-
    catch(cm_dispatch, E, cm_emit_internal(E)).

cm_dispatch :-
    json_read_dict(user_input, Spec),
    is_dict(Spec),
    Mode = Spec.get(mode, ""),
    (   Mode == "function"
    ->  cm_run_function(Spec)
    ;   Mode == "unit"
    ->  cm_run_unit(Spec)
    ;   cm_emit_error(bad_spec, "unknown mode")
    ).


% ---------------------------------------------------------------------------
% result emission
% ---------------------------------------------------------------------------

:- dynamic cm_nonce/1.

cm_nonce_value(N) :-
    (   cm_nonce(N)
    ->  true
    ;   N = ""
    ).

cm_emit_json(Dict0) :-
    cm_nonce_value(N),
    Dict = Dict0.put(nonce, N),
    % width(0): the marker protocol is one line per result.
    with_output_to(string(S), json_write_dict(current_output, Dict, [width(0)])),
    format('~w ~w ~w~n', ['__CORNMARK_RESULT__', N, S]),
    flush_output.

% Results cross the boundary in the shared tagged-JSON encoding's
% ``str`` tag: {"ok":true,"result":{"t":"str","v":"<term text>"}}.
cm_emit_ok(Term) :-
    cm_emit_json(_{ok: true, result: _{t: "str", v: Term}}).

cm_emit_cases(Cases) :-
    cm_emit_json(_{ok: true, cases: Cases}).

cm_emit_error(Type, Message) :-
    cm_emit_json(_{ok: false, error: _{type: Type, message: Message}}).

cm_emit_internal(E) :-
    term_string(E, S, []),
    cm_emit_json(_{ok: false, error: _{type: internal, message: S}}).


% ---------------------------------------------------------------------------
% shared helpers
% ---------------------------------------------------------------------------

cm_spec_get(Spec, Key, Value) :-
    (   get_dict(Key, Spec, Value)
    ->  true
    ;   throw(error(missing_field(Key), _))
    ).

cm_set_nonce(Nonce) :-
    retractall(cm_nonce(_)), asserta(cm_nonce(Nonce)).

cm_load_sources(Files) :-
    forall(member(F, Files),
           catch(load_files(F, [silent(true)]),
                 E,
                 throw(error(load_failed(F, E), _)))).

cm_load_failed_message(F, E, M) :-
    term_string(E, ES, []),
    format(string(M), "failed to load ~w: ~w", [F, ES]).

cm_parse_pred(NameArity, Name, Arity) :-
    atomic_list_concat(Parts, '/', NameArity),
    (   Parts = [NameS, ArityS],
        atom(NameS),
        atom_number(ArityS, Arity),
        Arity >= 0
    ->  Name = NameS
    ;   throw(error(bad_predicate, _))
    ).

% term_string/3 parses a full term and rejects trailing garbage.
cm_parse_arg_text(Text, Term) :-
    catch(term_string(Term, Text, [module(user)]),
          E,
          throw(error(bad_argument(E), _))).

cm_term_to_text(Term, Text) :-
    catch(term_string(Term, Text, [quoted(true)]),
          E,
          throw(error(bad_result(E), _))).


% ---------------------------------------------------------------------------
% function mode
% ---------------------------------------------------------------------------

cm_run_function(Spec) :-
    cm_spec_get(Spec, nonce, Nonce), cm_set_nonce(Nonce),
    cm_spec_get(Spec, files, Files),
    cm_spec_get(Spec, pred, PredSpec),
    cm_spec_get(Spec, args, ArgTexts),
    catch(cm_function_body(Files, PredSpec, ArgTexts),
          E,
          cm_emit_function_error(E)).

cm_emit_function_error(error(load_failed(F, E), _)) :- !,
    cm_load_failed_message(F, E, M),
    cm_emit_error(load_error, M).
cm_emit_function_error(error(bad_predicate, _)) :- !,
    cm_emit_error(arity_mismatch, "invalid target_function 'name/arity'").
cm_emit_function_error(error(bad_argument(E), _)) :- !,
    term_string(E, S, []),
    cm_emit_error(bad_literal, S).
cm_emit_function_error(error(bad_result(_), _)) :- !,
    cm_emit_error(bad_result, "result term could not be serialized").
cm_emit_function_error(error(unbound_result, _)) :- !,
    cm_emit_error(unbound_result,
                  "predicate succeeded without binding its output argument").
cm_emit_function_error(error(missing_function(_), _)) :- !,
    cm_emit_error(missing_function, "target predicate is not defined").
cm_emit_function_error(error(arity_mismatch(_), _)) :- !,
    cm_emit_error(arity_mismatch, "case arity does not match target_function").
cm_emit_function_error(error(call_failed(E), _)) :- !,
    term_string(E, S, []),
    cm_emit_error(prolog_error, S).
cm_emit_function_error(error(missing_field(K), _)) :- !,
    format(string(M), "missing spec field ~w", [K]),
    cm_emit_error(bad_spec, M).
cm_emit_function_error(_) :-
    cm_emit_internal(unexpected_error).

cm_function_body(Files, PredSpec, ArgTexts) :-
    cm_load_sources(Files),
    cm_parse_pred(PredSpec, Name, Arity),
    (   current_predicate(user:Name/Arity)
    ->  true
    ;   throw(error(missing_function(Name/Arity), _))
    ),
    length(ArgTexts, NArgs),
    (   NArgs =:= Arity
    ->  Mode = value
    ;   Arity =:= NArgs + 1
    ->  Mode = output
    ;   throw(error(arity_mismatch(NArgs/Arity), _))
    ),
    maplist(cm_parse_arg_text, ArgTexts, ArgTerms),
    (   Mode == value
    ->  Goal =.. [Name|ArgTerms],
        (   catch(call(Goal), E, throw(error(call_failed(E), _)))
        ->  Result = true
        ;   Result = false
        )
    ;   append(ArgTerms, [OutVar], CallArgs),
        Goal =.. [Name|CallArgs],
        (   catch(call(Goal), E, throw(error(call_failed(E), _)))
        ->  (   var(OutVar)
            ->  throw(error(unbound_result, _))
            ;   Result = OutVar
            )
        ;   Result = false
        )
    ),
    cm_term_to_text(Result, Text),
    cm_emit_ok(Text).


% ---------------------------------------------------------------------------
% unit (plunit) mode
% ---------------------------------------------------------------------------

cm_run_unit(Spec) :-
    cm_spec_get(Spec, nonce, Nonce), cm_set_nonce(Nonce),
    cm_spec_get(Spec, files, Files),
    cm_spec_get(Spec, test_file, TestFile),
    cm_spec_get(Spec, timeout, Timeout),
    catch(cm_unit_body(Files, TestFile, Timeout),
          E,
          cm_emit_unit_error(E)).

cm_emit_unit_error(error(load_failed(_, _), _)) :- !,
    cm_emit_error(load_error, "failed to load test sources").
cm_emit_unit_error(error(missing_field(K), _)) :- !,
    format(string(M), "missing spec field ~w", [K]),
    cm_emit_error(bad_spec, M).
cm_emit_unit_error(_) :-
    cm_emit_internal(unexpected_error).

cm_unit_body(Files, TestFile, Timeout) :-
    cm_load_sources(Files),
    cm_load_sources([TestFile]),
    findall(Unit-Name,
            current_test(Unit, Name, _, _, _),
            Pairs0),
    sort(Pairs0, Pairs),
    maplist(cm_run_one_test(Timeout), Pairs, Cases),
    cm_emit_cases(Cases).

cm_run_one_test(Timeout, Unit-Name, _{name: NameText, status: Status}) :-
    format(string(NameText), '~w:~w', [Unit, Name]),
    catch(cm_one_test_body(Unit, Name, Timeout, Status0),
          _,
          Status0 = error),
    Status = Status0.

cm_one_test_body(Unit, Name, Timeout, Status) :-
    (   catch(run_tests(Unit:Name, [summary(S), timeout(Timeout)]),
              _,
              fail)
    ->  (   S.passed > 0
        ->  Status = passed
        ;   S.failed > 0
        ->  Status = failed
        ;   S.timeout > 0
        ->  Status = failed
        ;   Status = skipped
        )
    ;   Status = error
    ).
