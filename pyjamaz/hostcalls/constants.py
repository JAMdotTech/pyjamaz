from enum import Enum


# GP-0.8.0-section:B.1
class HostCallResult(Enum):
    NONE = 2 ** 64 - 1
    WHAT = 2 ** 64 - 2
    OOB = 2 ** 64 - 3
    WHO = 2 ** 64 - 4
    FULL = 2 ** 64 - 5
    CORE = 2 ** 64 - 6
    CASH = 2 ** 64 - 7
    LOW = 2 ** 64 - 8
    HUH = 2 ** 64 - 9
    OK  = 0

# GP-0.8.0-section:B.1
class InnerPVMResult(Enum):
    HALT = 0
    PANIC = 1
    FAULT = 2
    HOST = 3
    OOG = 4

class HostCallDebug(Enum):
    log            = 100


# GP-0.8.1 Appendix B.5.1 and B.5.3
class HostCallGeneral(Enum):
    gas               = 0  #ΩG
    grow_heap         = 1  #ΩR
    fetch             = 2  #ΩY
    lookup            = 3  #ΩL
    read              = 4  #ΩR
    write             = 5  #ΩW
    info              = 6  #ΩI


# GP-0.8.1 Appendix B.5.3
class HostCallAccumulate(Enum):
    bless                  = 16  #ΩB
    assign                 = 17  #ΩA
    designate              = 18  #ΩD
    checkpoint             = 19  #ΩC
    new                    = 20  #ΩN
    upgrade                = 21  #ΩU
    transfer               = 22  #ΩT
    eject                  = 23  #ΩJ
    query                  = 24  #ΩQ
    solicit                = 25  #ΩS
    forget                 = 26  #ΩF
    _yield                 = 27  #Ω♉︎
    provide                = 28  #Ω♈︎
    supervisor             = 29  #ΩV


# GP-0.8.1 Appendix B.5.2
class HostCallRefine(Enum):
    historical_lookup      = 7  #ΩH
    export                 = 8  #ΩE
    compile                = 9  #ΩΓ
    machine                = 10  #ΩM
    peek                   = 11  #ΩP
    poke                   = 12  #ΩO
    pages                  = 13  #ΩZ
    invoke                 = 14  #ΩK
    expunge                = 15  #ΩX
