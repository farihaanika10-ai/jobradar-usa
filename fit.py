"""Explainable vacancy screening. The candidate inventory is supplied privately at runtime."""
import json
import os
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit
import jobradar as radar

STRONG="Strong match"
POTENTIAL="Potential match"
STRETCH="Stretch opportunity"
LEVELS=(STRONG,POTENTIAL,STRETCH)
STAGES=("retrieved","open","US","relevant","experience qualified","technical match","sponsorship cleared","strong")
def profile():
    raw=os.getenv("JOBRADAR_PROFILE")
    if not raw:
        raise ValueError("Set JOBRADAR_PROFILE to the private qualifications JSON.")
    d=json.loads(raw)
    for name in ("professional_months","analysis_intern_months","hands_on_months","skills","hands_on","exposure","masters","bachelors"):
        if name not in d:
            raise ValueError("Incomplete private qualifications")
    return d

# Multiword expressions consume the complete product name, so SQL Server is not generic SQL.
ALIASES={
    "SQL Server":r"(?:ms |microsoft )?sql[ -]?server|mssql|t-sql|transact-sql","Oracle":r"oracle(?: database)?|pl/sql",
    "PostgreSQL":r"postgres(?:ql)?","SQL":r"sql(?![- ]?server)","RDS":r"(?:amazon |aws )?rds",
    "Office":r"(?:ms|microsoft) office(?: suite)?","Microsoft 365":r"(?:office|microsoft|ms|o) ?365|m365",
    "Windows Server":r"windows server","Windows":r"windows(?! server)","Entra ID":r"entra id|azure ad",
    "Python":r"python(?:3)?","Git":r"git(?:hub|lab)?|bitbucket","CI/CD":r"ci[/ -]cd|continuous integration",
    "Power BI":r"power ?bi","Excel":r"(?<!to )excel(?!lent| at | in )|pivottables?|vlookup","ETL":r"etl|elt|extract,? transform",
    "data modeling":r"data model(?:ling|ing|s)?|relational (?:database )?design|erds?|schema design",
    "data validation":r"data (?:integrity|cleansing|cleaning|quality|validation|reconciliation)|validat\w+ (?:the )?data",
    "performance tuning":r"(?:query|sql|database|performance) (?:performance|optimization|tuning)|index tuning",
    "migration":r"(?:data(?:base)?|schema|sql|application) (?:conversion|migration)s?",
    "backup":r"back[ -]?ups?|database recovery","RBAC":r"rbac|role.based access(?: control)?|database permissions",
    "support":r"(?:application|systems?|desktop|user|help ?desk|end.user|technical|it|software) support|service desk",
    "testing":r"user acceptance|uat|test cases|regression testing|integration testing|software testing",
    "requirements":r"(?:business|system|functional|technical) requirements|requirements (?:gathering|analysis)|gather\w* requirements",
    "dashboards":r"dashboards?|data visualization","reporting":r"(?:operational|data|management|regulatory|financial|ad hoc|sql|analytical|business) report(?:ing|s)?|report (?:writing|development)",
    "REST":r"rest(?:ful)? apis?","documentation":r"technical documentation|runbooks?",
    "virtual machines":r"virtual machines?|virtualization","firewalls":r"firewalls?","TLS":r"ssl|tls",
    "AWS":r"aws|amazon web services","GCP":r"gcp|google cloud","R":r"(?-i:R)(?=,|/| programming| and Python| or Python| statistical)",
    "SAS":r"(?-i:SAS)","Epic":r"(?-i:Epic)(?! story)","Java":r"java(?!script)","C#":r"c#","C++":r"c\+\+",
    "ML":r"machine learning|deep learning","Kubernetes":r"kubernetes|k8s","Spark":r"apache spark|pyspark|(?-i:Spark)(?! meaningful| connections| curiosity| interest| joy| change| innovation)",
    "certification":r"compTIA \w+\+?|cissp|pmp|ccna|cisa|cism|rhce|rhcsa|itil certification|security\+|azure certified",
    "warehouse":r"data warehous(?:e|ing)|dimensional modeling","finance domain":r"financial instruments|market data symbology|investment banking experience",
    "clinical domain":r"clinical workflows?|medical coding|healthcare claims|claims data|clinical trial management",
    "external support":r"customer.facing (?:technical )?support|external customer support",
    "language":r"(?:fluent|bilingual|fluency) (?:in )?(?:spanish|french|german|mandarin|portuguese)",
}
for token in ("DHCP|VPN|macOS|Visio|Google Docs|Microsoft Fabric|Azure Data Factory|Anaplan|Kibana|Confluence|SaaS implementation|SAP HANA|PySpark|Kotlin|SFTP|Power Platform|GitHub Actions|Microsoft Dynamics|Hadoop|Airtable|DataStage|Okta|Zendesk|Epicor|Tableau Server|Sharepoint administration|Minitab|Yardi|TSO|Pharmacy claims|SNMP|multicast networking|AWS Glue|Oracle Database|NetSuite|Google Workspace|QuickSight|PowerShell|data science|MySQL|MariaDB|Linux|Bash|Jira|Tableau|Active Directory|DNS|TCP/IP|JSON|replication|Grafana|Prometheus|troubleshooting|SharePoint|SSMS|Canvas|SPSS|Azure|DB2|PLSQL|SQLAlchemy|PowerShell|ServiceNow|Salesforce|Workday HCM|SAP|ERP|CRM|Banner|PeopleSoft|Intune|SCCM|IAM|VBA|Access database|dbt|Snowflake|Databricks|BigQuery|Kafka|Airflow|Redshift|Fivetran|Informatica|DAX|Power Query|Power Apps|Power Automate|SSIS|SSAS|SSRS|Looker|Qlik|Alteryx|Crystal Reports|Cognos|MicroStrategy|HL7|REDCap|EHR|EMR|Cerner|Clarity certification|Meditech|JavaScript|TypeScript|Node.js|Ruby|Spring Boot|React.js|Django|PHP|Golang|Scala|.NET|Rust|Docker|VMware|vSphere|Ansible|Terraform|Okta|Splunk|SIEM|Cisco|Palo Alto Networks|Fortinet|RHEL|Unix|Oracle RAC|MongoDB|Elasticsearch|Redis|NoSQL|DynamoDB|PyTorch|pandas|NumPy|Hadoop|SAS programming|GIS|ArcGIS|Qualtrics|Stata|Matlab|HIPAA|WMS|JDE|NetSuite|PowerShell scripting|Zendesk|Kotlin|Selenium|Cypress|Ruby on Rails|DuckDB|Oracle EBS|QuickBooks|HubSpot|FIS|Fiserv|ITIL|VMware ESXi|Maximo|Marketo|Google Analytics|Google Tag Manager|Service Cloud|Smartsheet|Workday Studio|Jenkins|Datadog|BGP|OSPF|Citrix|Veeam|JAMF|RPA|UiPath|Mulesoft|Boomi|Apex|SOQL|FHIR|FHIR APIs|SOC 2|NIST|FedRAMP|HITRUST|CMMC|Netsuite|SharePoint Online").split("|"):
    ALIASES.setdefault(token,re.escape(token))
from functools import lru_cache
TOOLS=re.compile(r"(?<![\w])(?:"+"|".join(ALIASES.values())+r")(?![\w])",re.I)
TERMS=[(key,re.compile(expr,re.I)) for key,expr in ALIASES.items()]
@lru_cache(maxsize=2048)
def canonical(token):
    return next((name for name,pat in TERMS if pat.fullmatch(token)),token)
def tools(s):
    return {canonical(m[0]) for m in TOOLS.finditer(s)}

US_NAME=re.compile(r"\b(?:united states(?: of america)?|usa|washington,? d\.?c\.?|district of columbia|u\.s\.a?)\b",re.I)
CITIES=re.compile(r"\b(?:San Francisco|SF Bay Area|New York City|NYC|Bay Area|Boston|Chicago|Seattle|San Diego|Menlo Park|San Jose|Los Angeles|Denver|Palo Alto|Dallas|Houston|Atlanta|Portland|Phoenix|Minneapolis|San Antonio|Philadelphia|Salt Lake City|Mountain View|Austin|Pittsburgh|Brooklyn|Manhattan|Sunnyvale|Washington DC|Reno|Las Vegas|Raleigh|Cupertino|Boulder|Charlotte|Indianapolis|Detroit|Nashville|Cincinnati|Baltimore|Orlando|Redmond|Jersey City|Bellevue|Santa Clara|San Mateo|Cambridge, MA)\b",re.I)
CODES="AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
FOREIGN=re.compile(r"(?:,\s*(?:CR|MX|AU|UK|NZ|BR|FR|GB|QC|BC|NL|ON|AB)(?:$|[ )])|\b(?:canada|ontario|british columbia|toronto|quebec|montreal|vancouver, bc|sydney|australia|india|europe|uk|united kingdom|israel|brazil|germany|mexico|ireland|poland|singapore|argentina|colombia|costa rica|spain|emea|latam|apac|romania|south africa|netherlands|france|belgium|philippines|london|africa|tbilisi|austria|new zealand|hyderabad|bengaluru|tokyo)\b)",re.I)
def in_us(location,description="",country=""):
    import continuous as w
    if str(country).upper() in ("US","USA","UNITED STATES"):return True
    if country and str(country).lower() not in ("none","null"):return False
    for part in re.split(r"\s*(?:;|\|| / )\s*",location or ""):
        if US_NAME.search(part) or re.search(r"\bUS\b",part):return True
        if re.search(r"\b(?:remote|hybrid|onsite)\b.{0,10}\bu\.?s\.?\b",part,re.I):return True
        if FOREIGN.search(part) and not re.search(r"\bNew Mexico\b|Ontario, CA\b",part,re.I):continue
        if CITIES.search(part) or w.STATE_NAMES.search(part.strip()) or re.search(r"(?:, |^| - |,|\()("+"|".join(CODES)+r")(?:$|[ ,)/-])",part.strip()):return True
    return bool(re.search(r"\b(?:remote (?:within|in|across|from)|based (?:anywhere )?in|must (?:reside|live) in|open to (?:all )?candidates (?:in|across)) (?:the )?(?:united states|U\.?S\.?A?)\b",description,re.I) and not FOREIGN.search(location or ""))

TITLE=re.compile(r"\b(?:databases?|dbas?|mysql|mariadb|postgres(?:ql)?|sql|data (?:analyst|engineer|quality|integrity|integration|management|specialist|coordinator|operations|conversion|migration|systems|reporting|services|steward|validation|processing|technician|support|associate|administrator|warehouse|governance|research)|analytics (?:analyst|engineer|specialist|associate)|etl|business (?:systems?|intelligence|analyst|application)|report(?:s|ing)? (?:analyst|developer|specialist)|bi (?:analyst|developer)|insights analyst|systems? (?:analyst|admin\w*|engineer|support|specialist)|(?:application|applications|software|it|information technology|technical|production|desktop|platform|infrastructure|help.?desk|service desk|linux|network|enterprise|product|user|computer) (?:systems? |support )?(?:administrator|support|analyst|specialist|technician|engineer)|research (?:data )?analyst|institutional research|implementation (?:consultant|analyst|specialist|engineer)|operations analyst|informatics|quality assurance analyst|integration analyst|identity and access|access management|technology analyst|report writer)\b",re.I)
DUTY=re.compile(r"\b(?:analy[sz]\w*|validat\w+|monitor\w*|administ\w+|maintain\w*|design\w*|implement\w*|configur\w+|build\w*|support\w*|troubleshoot\w*|migrat\w*|writ\w+|develop\w*|creat\w+|extract\w*|manag\w*|mainten\w+|reconcil\w+|perform\w*|investigat\w*|provision\w*|review\w*|optimi[sz]\w+|upgrad\w*|resolv\w*|gather\w*|defin\w+|ensur\w+)\b[^.\n]{0,125}?\b(?:sql|datasets?|data (?:integrity|quality|validation|models?|pipelines?|extraction|analysis|migration|conversion|visualization|collection|reconciliation|warehouses?)|analyti(?:cs|cal) reports?|dashboards?|databases?|schemas?|queries|indexes|backups?|servers?|end.user|technical (?:issues|support)|user (?:accounts?|access)|applications? (?:support|issues|access)|business requirements|system requirements|linux|active directory|ETL|software issues|IT systems|IT support|access controls?|tableau|power bi|reports? (?:using|with)|windows server|data\b.{0,32}(?:sql|excel|python|tableau))\b",re.I)
OUT=re.compile(r"\b(?:intern(?:ship)?|chief|vp|vice president|executive director|director|principal|distinguished|head of|product manager|engineering manager|registered nurse|nurse practitioner|clinician|attorney|physician|pharmacist|account executive|account manager|sales (?:manager|director|representative|engineer)|recruiter|physician assistant|medical assistant|truck driver|receptionist|teacher|physiotherapist|therapist|physical therapy|dentist|veterinarian|cashier|mechanic|surgeon|fellowship|staff software|staff data|staff engineer|staff security|vp|postdoctoral)\b",re.I)
SENIOR=re.compile(r"\b(?:sr|senior|lead|architect|manager|supervisor|iii|iv|staff)\b",re.I)
ANCHOR=set("SQL|MySQL|MariaDB|PostgreSQL|Python|Linux|Bash|data validation|data modeling|Power BI|Tableau|Microsoft 365|Windows Server|Active Directory|ETL|migration|backup|RBAC|support|performance tuning|testing|requirements|dashboards|reporting|replication|virtual machines|firewalls|Entra ID|DNS".split("|"))
HARD=re.compile(r"\b(?:requires?|must(?: have| be| possess)?|required|minimum|at least|mandatory|essential|needs? to|should have|you(?:'ll| will) need|proficien\w* in|expertise in|experience (?:with|using|in)|hands.on|working knowledge of|ability to|knowledge of|familiarity with|demonstrated)\b",re.I)
SOFT=re.compile(r"\b(?:preferred|preferably|preference|bonus(?: points)?|desirable|optional|nice[ -]to[ -]have|is (?:also )?a (?:strong |big |major |huge )?plus|a plus|an asset|advantageous|would be great|added advantage|not (?:strictly )?required|ideally|plus if|would be helpful|extra credit)\b",re.I)
HEADER=re.compile(r"^(?:what (?:you(?:'ll| will) (?:need|bring)|we(?:'re| are) looking for)|what it takes|qualifications|requirements|skills|experience|minimum|basic qualifications|who you are|your background|must.haves?|you have|you bring|education|about you|you should|technical competencies|key qualifications|you are|you might thrive|to be successful|the ideal candidate|we need)",re.I)
RESET=re.compile(r"^(?:about |compensation|benefits|perks|salary|responsibilities|duties|in this role|what you(?:'ll| will) do|the role|your role|what we offer|equal opportunity|why join|how we work|what we do|job description|additional information)",re.I)
def clauses(text):
    mode="other"
    for raw in text.replace("’","'").splitlines():
        line=raw.strip(" \t•*-·#")
        if not line:continue
        heading=line.split(":",1)[0].strip()
        if len(heading)<85 and not radar.YEARS.search(heading):
            if RESET.match(heading):mode="other"
            elif re.match(r"^(?:preferred|desired|optional|additional (?:preferred|skills)|bonus|nice.to.have|pluses|would be a plus|extra credit|it.s a plus)",heading,re.I):mode="preferred"
            elif re.match(r"^(?:must.haves?|basic qualifications|minimum (?:education|experience|skills|qualifications|requirements)|required (?:skills|qualifications|experience)|core competencies|other qualifications|technical qualifications|qualifications|what (?:you|we)|you will need|your (?:background|qualifications)|your skills|education and|(?:job )?requirements|essential (?:skills|qualifications)|skills and experience|who you are|what it takes|you$|experience$|about you$)",heading,re.I):mode="required"
        line=re.sub(r"\s+\(([^()]{0,80}(?:preferred|nice to have|optional|bonus|a plus)[^()]{0,15})\)",r"; \1",line,flags=re.I)
        line=re.sub(r"(\brequired\b)\s*(?:,|and)\s*",r"\1; ",line,flags=re.I)
        # Separate a mandatory minimum following an inline preference.
        line=re.sub(r"(,\s*preferably [^,;]+),\s*(?:and )?(?=(?:have |with )?(?:at least |a minimum of )?\d)",r"\1; ",line,flags=re.I)
        for piece in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])|[;•]|,\s+(?=(?:but |and )?(?:ideally|preferably|preferred|bonus|nice to have|optional|(?:\d+\+? years? )?[^,]{1,40}\b(?:preferred|a plus)\b))",line):
            piece=piece.strip()
            if not piece or re.fullmatch(r"(?:required|preferred|basic|minimum|technical|other|core)?\s*(?:skills|experience|education|qualifications|requirements|nice to haves?|skills & qualifications|education and/or experience)\s*:?",piece,re.I):continue
            # Recruitment copy and responsibilities to learn after hiring do
            # not impose a pre-hire experience or product requirement.
            if re.search(r"^(?:we believe in investing|build (?:increasing )?(?:expertise|knowledge) in|develop and maintain current knowledge|actual compensation may vary|equivalent practical experience is welcome|we welcome applicants|we encourage you to apply|our ideal candidate is interested in learning|we know that diverse|as an equal opportunity employer)|(?:100% (?:skill|experience)|even if you (?:aren't|don't) meet|years (?:of age|old to apply))",piece,re.I):continue
            if re.search(r"\bor (?:you are |are |you're |the )?(?:motivated|willing|ability|willingness|eager) to learn(?: quickly)?[.!]?$",piece,re.I) and not re.search(r"\b(?:must have|minimum|mandatory|required)\b",piece,re.I):
                yield piece,"preferred"
                continue
            mandatory=bool(re.search(r"\b(?:must|mandatory|required|minimum|bachelor(?:'s|s)? degree|master(?:'s|s)? degree|Ph\.?D\.?|doctorate)\b",piece,re.I))
            if mode=="preferred" and not re.search(r"\b(?:must|mandatory|required|minimum)\b",piece,re.I):mandatory=False
            soft=SOFT.search(piece) or (mode=="preferred" and not mandatory)
            yield piece,("preferred" if soft else "required" if mandatory or mode=="required" or HARD.search(piece) and not re.search(r"\b(?:we value|our benefits|our company|we offer|equal opportunity|reasonable accommodation|will be required by law)\b",piece,re.I) else "other")
NUM="zero one two three four five six seven eight nine ten eleven twelve".split()
def num(x):return float(x) if x.replace(".","").isdigit() else NUM.index(x.lower())
SPAN=re.compile(r"(?<![.\d])\b(\d{1,2}(?:\.\d+)?|"+"|".join(NUM)+r")(?:\s*\(\d+\))?\s*(?:\+|(?:[-–—]|to)\s*\d+\+?|or more)?\s*(years?|yrs?|months?|mos?)\b",re.I)
SUB=re.compile(r"(master(?:'s|s)?|bachelor(?:'s|s)?|ph\.?d\.?|graduate)(?: degree)?[^.\n]{0,58}?(?:substitut\w* (?:for )?|in lieu of |replac\w* |count\w* (?:as|for) |equivalent to )(up to )?(\d+|one|two|three|four|five)\s+years?",re.I)
def experience(parts,cv):
    required=[];preferred=[];credits=[];uncertain=False
    for line,mode in parts:
        if re.search(r"\b(?:or equivalent|equivalent combination|equivalent education|or comparable experience)\b",line,re.I) and required and mode!="preferred" and not SPAN.search(line) and required[-1][0]>cv["professional_months"]:
            uncertain=True
        if not SPAN.search(line) and not re.search("no (?:prior )?experience (?:is )?required",line,re.I):continue
        if re.search(r"\bno (?:prior |previous )?experience (?:is )?required",line,re.I):required.append((0,line,"general"));continue
        sub=SUB.search(line)
        if sub and mode!="preferred":
            deg=sub[1].lower()
            if re.search(r"degree in|degree with a major|in (?:engineering|chemistry|biology|statistics|accounting)",sub[0],re.I) and str(cv["masters"]).lower() not in sub[0].lower():
                uncertain=True
                line=line.replace(sub[0],"")
                sub=None
            if not sub:
                if not SPAN.search(line):continue
                deg=""
            if (deg.startswith(("master","graduate")) and cv["masters"]) or (deg.startswith("bachelor") and cv["bachelors"]):
                credits.append((num(sub[3])*12,sub[0]))
                if sub[2] or re.search(r"\bmay\b",sub[0],re.I):uncertain=True
            if sub:line=line.replace(sub[0],"")
        choices=[]
        for m in SPAN.finditer(line):
            before=line[:m.start()];after=line[m.end():]
            if re.search(r"(?:over the|past|last|founded|every|within|annually|more than a|next|celebrating|vesting over|vesting period of|history of|for over)\s+$",before,re.I):continue
            if re.match(r"\s*(?:ago|old|of age|of service|anniversary|of operation|in business|after|of employment|from|of history|of success|of growth|to vest|of vesting|of innovation|of industry leadership|of building the company)",after,re.I):continue
            if re.search(r"\b(?:we have|our company|we've|we bring|company has|our team has|customers|founded in|collective|combined)\b",line,re.I) and mode=="other":continue
            if not re.search(r"prefer|experien|background|\bworking|proficien|building|professional|developing|degree|(?:years?|months?) (?:of |in |with |using )|required|expertise|minimum|hands.on|bachelor|master|yrs? (?:in|with)|\+ years",line,re.I):continue
            if re.search(r"(?:bachelor|master|degree|college|university)\s*$",after[:10],re.I) and not re.search("experience",line,re.I):continue
            val=round(num(m[1])*(1 if m[2].lower().startswith("mo") else 12))
            if mode=="preferred":preferred.append(val);continue
            ctx=after[:120]
            if re.search(r"professional|full.time|non.internship|industry|employment|paid|production|work experience",line,re.I):kind="professional"
            elif set(cv["hands_on"]) & tools(ctx) or re.search(r"\bdatabases?\b",ctx,re.I) and not re.search("administ",ctx,re.I):kind="hands_on"
            elif re.search(r"data analy|analysis|reporting",ctx,re.I):kind="analysis"
            else:kind="general"
            choices.append((val,line,kind))
        if choices:
            degrees=bool(re.search(r"degree|bachelor|master|ph\.?d|equivalent",line,re.I))
            if len(choices)>1 and re.search(r"\bor\b",line,re.I) and degrees:
                if re.search(r"ph\.?d\.?|doctorate",line,re.I):uncertain=True
                choices=[min(choices,key=lambda t:t[0])]
            if required and (re.match(r"^or\b",line,re.I) or re.search(r"\bor\s*$",required[-1][1],re.I)) and degrees:
                choices=[min([required.pop()]+choices,key=lambda t:t[0])]
            required+=choices
    if credits and required:
        i=max(range(len(required)),key=lambda i:required[i][0])
        val,line,k=required[i]
        required[i]=(max(0,val-max(v for v,_ in credits)),line,k)
    worst=0;proof=[]
    for months,line,kind in required:
        have=cv["professional_months"]
        if kind=="hands_on":have=cv["hands_on_months"]
        if months and re.search(r"\b(?:experience (?:in|as|with|supporting) (?:a |an )?(?:software engineer|data engineer|business analyst|project manag|data scientist|helpdesk technician|network administrator|security analyst|product manager|developer|financial analyst|machine learning|customer service|technical sales|cloud engineer|DevOps)|of project management|as a people manager)",line,re.I):
            uncertain=True
        if kind=="analysis" and not re.search("professional|full.time|industry",line,re.I):have+=cv["analysis_intern_months"]
        if kind=="general" and months>have and re.search(r"equivalent|combination|substitut",line,re.I):uncertain=True
        worst=max(worst,months-have)
        proof.append(line[:240])
    return dict(months=max([v for v,_,_ in required],default=None),preferred=max(preferred,default=None),
                gap=worst,conditional=uncertain,credit=[p for _,p in credits],experience_evidence=proof)


RESTRICTION=re.compile(
    r"\b(?:visa |employment |immigration |work )?sponsorship (?:available|offered|provided|supported)?\s*[:–-]?\s*no\b|"
    r"\bwithout (?:restriction or )?(?:requiring|(?:the )?need (?:of|for))[, ]+(?:now or in the future,? |current or future |any |employment |employer |visa |work )*sponsorship\b|"
    r"\b(?:not (?:currently )?offering|no) (?:visa transfers? and/or )?(?:visa )?sponsorships\b|"
    r"\b(?:secret|security) clearance,? or the ability to obtain one\b|"
    r"\b(?:must be|must hold|must have|requires?|limited to|only (?:open|available) to|restricted to)\s+(?:an? |either |active |current |valid |the |eligible )*(?:\([a-z0-9]+\) )?(?:u\.?s\.? (?:citizens?|citizenship|persons?|nationals?)|permanent resident|green card|(?:dod |top |secret |security |ts/sci )+clearance)|"
    r"(?:active|current) (?:dod |top |secret |security |poly |polygraph |full.scope |ci )*clearance|(?:must have|require[sd]?|active|current) (?:an? )?(?:full.scope |ci )?poly(?:graph)?\b|(?:ability|eligible|eligibility|able) to (?:obtain|maintain|secure)[^.\n]{0,50}clearance|"
    r"(?:clearance|u\.?s\.? citizenship) (?:is )?(?:mandatory|required)|u\.?s\.? (?:citizens?|persons?) only|"
    r"(?:no |without (?:any |the need for |current or future |requiring |present or future |now or in the future )*)(?:any |future |employment |immigration |work |visa |employer |h-?1b |work authorization )*sponsorship|"
    r"(?:do(?:es)? not|will not|cannot|can't|unable to|not (?:currently )?(?:eligible|able|available|offering|providing)|won't|not going to)[^.\n]{0,80}\bsponsor(?:ing|ship)?\b|"
    r"(?:sponsorship|sponsoring visas)[^.\n]{0,50}(?:not (?:be )?(?:possible|provided|offered|available|supported|permitted)|unavailable)|"
    r"not (?:accepting|considering)[^.\n]{0,40}(?:visa|sponsorship)|\bts/sci\b",re.I)
CAUTION=re.compile(r"\b(?:ITAR|export.controlled|export authorization|U\.?S\.? person|public trust|security clearance|export regulations|federal background investigation)\b",re.I)
OFFER=re.compile(r"(?:we (?:can|will|do) (?:provide |offer )?(?:visa |immigration )?sponsor(?:ship)?\b|(?:visa|immigration|h-?1b) sponsorship (?:is |will be )?(?:available|offered|provided))",re.I)
MAY=re.compile(r"sponsorship (?:may|can) be (?:considered|available)|may sponsor (?:visa|h-?1b)",re.I)
def sponsor(s):
    clean=re.sub(r"\b(?:no (?:security )?clearance (?:is )?required|no (?:us |u\.s\. )?citizenship (?:is )?required|does not (?:currently )?require (?:a )?(?:security )?clearance|not required to be (?:a )?u\.?s\.? citizen)\b","",s,flags=re.I)
    clean=re.sub(r"without sponsorship for (?:an? )?export licen[cs]e","export authorization",clean,flags=re.I)
    reason=RESTRICTION.search(clean)
    if reason:
        if re.search(r"citizen|person|permanent resident|national",reason[0],re.I) and re.search(
                r"or (?:be )?(?:eligible|able) to obtain (?:the )?(?:required )?(?:export |government )?authori[sz]ation",clean,re.I):
            return "Eligibility review","export authorization alternative"
        return "Restricted",reason[0]
    limited=re.search(r"\bmay not be able to (?:employ|sponsor|support)[^.\n]{0,150}(?:work authorization|visa|sponsorship)",clean,re.I)
    if limited:return "Eligibility review","conditional work authorization"
    if CAUTION.search(clean):return "Eligibility review",CAUTION.search(clean)[0]
    conditional=re.search(r"\b(?:visa|immigration) sponsorship\b.{0,95}(?:case.by.case|dependent on|role.by.role)",clean,re.I)
    if conditional:return "May consider","case dependent"
    stated=re.search(r"\b(?:visa sponsorship(?: available)?\s*:\s*yes|(?:role|position) is eligible for (?:visa |immigration )?sponsorship|we sponsor (?:h-?1b )?visas|we offer [^.\n]{0,110}\bvisa sponsorship and relocation support)\b",clean,re.I)
    if stated:return "Explicit offer",stated[0]
    if OFFER.search(clean):return "Explicit offer",OFFER.search(clean)[0]
    if MAY.search(clean):return "May consider",MAY.search(clean)[0]
    return "Unknown",""

def unpack(source,slug,row):
    title=str(row.get("title") or "")
    raw=row.get("raw") or {}
    loc=row.get("location") or ""
    places=[];kind=row.get("kind") or "";desc=row.get("description") or "";country=""
    if source=="greenhouse" and raw:
        desc=radar.clean(raw.get("content"))
        places=[(p.get("location") or "") for p in raw.get("offices") or []]
    elif source=="lever" and raw:
        cats=raw.get("categories") or {}
        kind=cats.get("commitment") or ""
        country=raw.get("country") or ""
        places=cats.get("allLocations") or []
        body=[raw.get("descriptionPlain") or raw.get("description") or ""]
        for l in raw.get("lists") or []:body.extend([l.get("text") or "",l.get("content") or ""])
        body.append(raw.get("additionalPlain") or raw.get("additional") or "")
        desc=radar.clean("\n".join(body))
    elif source=="ashby" and raw:
        kind=raw.get("employmentType") or ""
        desc=radar.clean(raw.get("descriptionPlain") or raw.get("descriptionHtml"))
        country=((raw.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or ""
        for item in raw.get("secondaryLocations") or []:
            c=((item.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or ""
            if in_us(item.get("location",""),country=c):places.append((item.get("location") or "")+" US")
    if source=="greenhouse" and FOREIGN.search(loc) and not US_NAME.search(loc) and not re.search(r"\bUS\b",loc):
        places=[]
    us=in_us(loc,desc,country) or any(in_us(place) for place in places if place)
    if places and not in_us(loc,desc,country) and us:
        loc="; ".join(p for p in places if in_us(p))
    return title,loc,kind,desc,us

def requirements(parts,cv):
    have=set(cv["skills"])
    req=set();preferred=set();review=set();missing=set();evidence=[];open_questions=[]
    for s,mode in parts:
        if mode=="other" and not re.search(r"\b(?:develop|build|manage|maintain|configure|use|write|deploy|administer|support|design|create|implement)\w*\b",s,re.I):continue
        terms=tools(s)
        if mode=="preferred":
            preferred|=terms
            continue
        if re.search(r"(?:ph\.?d\.?|doctorate|doctoral degree|current licen[cs]e|active licen[cs]e|valid nursing licen[cs]e|must hold a .{1,28} certification)\b",s,re.I) and not re.search("bachelor|master|or equivalent",s,re.I):
            if mode=="required":missing.add("credential")
        if re.search(r"\b(?:bachelor|b\.s\.|master|degree in)",s,re.I) and mode=="required":
            if re.search(r"degree in|bachelor.{0,20} in |master.{0,20} in ",s,re.I):
                if not re.search(r"information systems|information (?:technology|management)|\bmis\b|related (?:technical )?(?:discipline|field|area|degree|major)|similar (?:field|discipline)|or equivalent|computer information|business information",s,re.I):
                    review.add("degree field")
            if re.search(r"bachelor(?:\x27s|s)?(?: degree)?\s+in\b",s,re.I) and not re.search(r"equivalent|master|higher|advanced degree|any field|any discipline|or education in",s,re.I):review.add("bachelor's field")
        if mode=="required" and re.search(r"\b(?:Linux (?:system administration and )?internals|hardware and software issues|(?:help ?desk|desktop support) role|network hardware|cluster administration|imaging desktops)\b",s,re.I):review.add("specialized systems experience")
        if re.search(r"\b(?:certifi(?:ed|cation)|licens(?:ed|ure|e))\b",s,re.I) and mode=="required" and not re.search(r"driver|obtain within|after hire",s,re.I):review.add("credential details")
        if mode=="required" and re.search(r"(?:production|professional|enterprise|hands.on).{0,38}(?:cloud|aws|azure|sql server|rds|snowflake|oracle|sap|fabric|intune|ehr)|(?:sql server|oracle|snowflake|aws|azure|rds).{0,32}(?:administration|production|expertise)",s,re.I):
            missing.add("production platform experience")
        if mode=="required" and re.search(r"\b(?:financial services|banking|insurance industry|healthcare industry|clinical|hospital setting|direct customer|medical records|higher education|warehouse management|telecom|benefits administration|accounting|payroll|human resources|retail|e.commerce|B2B SaaS|K.12|commodity|securities|trading|investments?|procurement|claims processing|finance industry|supply chain|sales operations|oncology|revenue cycle|property management|manufacturing)\b",s,re.I):
            if re.search("experience|knowledge|background|expertise|worked|familiar",s,re.I):review.add("domain experience")
        if mode=="required" and re.search(r"\b(?:expert|deep expertise|mastery|expertise in|advanced (?:proficiency|knowledge)|highly proficient|architected|at scale|large.scale|distributed systems|production.grade|production pipelines|statistical modeling|enterprise software|large data pipelines|complex pipelines|build software|coding interviews?|network routing)\b",s,re.I):
            review.add("depth of experience")
        if mode=="required" and re.search(r"\b(?:experience|proficiency|fluen\w*|expertise|knowledge|ability to|degree|must|required|familiarity|background)\b",s,re.I):
            evidence.append(s[:270])
            if not terms and re.search(r"early.career .{0,64}analytics,? or|^0[–-].*years of experience|^ability to (?:use|write) (?:SQL|python)|(?:^| )experience (?:in|with) (?:systems administration|application support|data analysis|database management|reporting or analytics|help desk|analytics|providing technical support)(?:\.|$)|(?:^| )experience working with relational databases|^experience (?:building|creating) (?:reports|dashboards)",s,re.I):
                continue
            if not terms and not re.search(r"participate in employee stock purchase|ability to independently manage tasks|^demonstrated ability to work on complex projects with multiple stakeholders|^ability to tell a compelling and data.driven story|^ability to work effectively|^experience working in cross.functional team|^0\s*[-–]\s*\d+ years of (?:work |prior )?experience\b|^equivalent (?:work |practical )?experience (?:will|may) (?:also )?be considered|^education and.or work experience requirements|^other knowledge, skills and abilities|work effectively with cross.functional teams|communication|collaborat|attention to detail|organizational|interpersonal|problem.solving|team player|multi.task|bachelor|master|degree|documentation|troubleshoot|customer service skills|presentations?|teamwork|verbal|written|analytical skills",s,re.I) and not re.search(r"\b(?:years?|months?) (?:of )?(?:(?:relevant|professional|related|work or internship|work|internship or work) )?experience[.]?\s*$|^ability to (?:work|communicate|lift|prioriti[sz]e|handle|manage multiple|learn|adapt|collaborate|explain)|willingness to learn|work (?:well |effectively )?(?:independently|in a team)|working (?:collaboratively|independently)|equal (?:employment|opportunity)|ability to quickly|completion of (?:a )?background|ability to meet deadlines",s,re.I) and len(s)>24:
                open_questions.append(s[:210])
        if not terms:continue
        if mode=="other":
            review|=terms-have
            continue
        # An alternative list is one requirement. Unrelated mandatory terms on
        # the same line are kept by handling separate conjuncts independently.
        for chunk in re.split(r"\s+(?:and|plus|as well as)\s+|,\s+(?=\w+\s+(?:required|mandatory))",s,flags=re.I):
            names=tools(chunk)
            if not names:continue
            options=bool(re.search(r"\bor\b|and/or|one of|such as|e\.g\.|like |including but not limited|(?:[A-Za-z]+[ ]?/[ ]?[A-Za-z]+)|equivalent|similar tools",chunk,re.I))
            if options and names&have:
                req|=names&have
            elif options and re.search(r"equivalent|similar|such as|e\.g\.|or comparable|like ",chunk,re.I):
                review|=names-have
            else:
                req|=names
    review.update(req & set(cv["exposure"]))
    missing.update(req-have-set(cv["exposure"]))
    return sorted(req),sorted(preferred-req),sorted(missing),sorted(review-missing),evidence,open_questions

def analyze(source,slug,row,cv,now=None):
    title,loc,kind,body,us=unpack(source,slug,row)
    result=dict(stage="retrieved",category=None,reason="",us=us,location=loc,skills=[],gaps=[],review=[],
                sponsorship="Not evaluated",required=[],preferred_skills=[],evidence=[],experience_evidence=[])
    def stop(reason):
        result["reason"]=reason
        return result
    end=radar.timestamp(row.get("end"))
    if row.get("closed") or (row.get("raw") or {}).get("isListed") is False or (end and end.date()<(now or datetime.now(timezone.utc)).date()):return stop("closed")
    if not title or not row.get("url") or urlsplit(row["url"]).scheme!="https":return stop("missing title or link")
    result["stage"]="open"
    if not us or re.search(r"eligible [–-] (?:costa rica|canada|india)|outside (?:the )?(?:united states|US) only",title,re.I):return stop("outside US or location unverified")
    result["stage"]="US"
    if not body.strip():return stop("description unavailable")
    if re.search(r"\b(?:talent (?:pool|network|community|pipeline)|evergreen requisition|general application|future (?:opportunities|openings|roles)|expression of interest|join our network|resume drop)\b",title,re.I) or re.search(r"(?:not (?:a |an |for a )?(?:specific|current|active|open) (?:position|opening|role|vacancy)|no (?:active|current) openings|no immediate opening|not (?:currently )?hiring for this (?:position|role))",body,re.I):
        return stop("no current vacancy indicated")
    if OUT.search(title) or re.search(r"\bintern(?:ship)?\b",kind,re.I):return stop("unrelated occupation or internship")
    title_signal=bool(TITLE.search(title))
    duties=list(dict.fromkeys(m[0].strip() for m in DUTY.finditer(body)))
    if not title_signal and not duties:return stop("no related duties or role")
    # Broad engineering and operations labels need direct evidence of the
    # relevant work. A single mention in a technology stack is insufficient.
    if re.search(r"\b(?:software engineer|software developer|platform engineer|infrastructure engineer|product engineer|systems engineer|engineer,? (?:backend|platform)|full.stack|embedded engineer|systems specialist|applications engineer|network engineer|security engineer|data center|facilities|marketing|credit policy|physical security|self.driving|vehicle operator)\b",title,re.I):
        if not re.search(r"database|postgres|mysql|data (?:quality|integration|conversion|analyst)|systems? (?:admin|support)|desktop support|linux|application support|technical support|data analytics|sql",title,re.I) and not (
                len(duties)>=2 and re.search(r"postgres|mysql|database (?:migration|backup|administration|tuning|monitoring)|schema (?:migration|design)|SQL (?:queries|reports|scripts)|windows server|active directory|user accounts|linux server",body,re.I)):
            return stop("unrelated engineering or operations scope")
    if re.search(r"\b(?:senior|sr|lead|manager|supervisor|architect|staff|iii|iv)\b",title,re.I) and not re.search(r"database|postgres|mysql|sql|\bdba\b|data analyst|data quality|business systems|system[s]? admin|data migration|application support|reporting|business intelligence",title,re.I):
        return stop("senior scope outside role family")
    if not title_signal and not re.search(r"analyst|administrator|technician|coordinator|associate|specialist|support|database|information|developer|operations|business|report|system|data|integration|implementation|consultant|research|technology|engineer|quality|analyt|access|migration|insight|intelligence|programmer",title,re.I) and len(duties)<2:
        return stop("incidental duty only")
    # Suppress incidental mentions in unrelated professions, not unfamiliar job titles.
    if not title_signal and re.search(r"sales|accounting|tax |finance manager|recruit|business development|product design|front.end|marketing manager|executive|full.stack|designer|underwriter|mechanical|construction|physician|counsel|scientist|accountant|financial advisor|machine learning|brand |attorney",title,re.I):
        return stop("unrelated primary duties")
    if not title_signal and not re.search(r"\b(?:sql|mysql|postgres\w*|mariadb|tableau|power ?bi|linux|database\w*|excel|python|active directory|windows server|microsoft 365|computer support|application support|data quality|business requirements|software testing)\b",body,re.I):return stop("incidental duty only")
    result.update(stage="relevant",via="title and duties" if title_signal and duties else "title" if title_signal else "duties",duties=duties[:4])
    parts=list(clauses(body))
    exp=experience(parts,cv)
    result.update(exp)
    s,why=sponsor(title+"\n"+body)
    result.update(sponsorship=s,restriction_evidence=why)
    req,optional,missing,review,proof,unresolved=requirements(parts,cv)
    skills=sorted((tools(body+"\n"+title)&set(cv["skills"])))
    anchor=((set(skills)-set(optional)) | (tools(" ".join(duties)) & set(skills))) & ANCHOR
    result.update(skills=skills,required=req,preferred_skills=optional,gaps=missing,review=review,evidence=proof,unclear=unresolved)
    if SENIOR.search(title):missing.append("senior scope")
    if not title_signal and re.search("support specialist|technical support|data|analyst|IT |technology|integration|reporting|research",title,re.I) and len(anchor)>=2:
        result["via"]="duties"
    if s=="Eligibility review":review.append("eligibility conditions")
    if re.search(r"part[ _-]?time|contract|temporary",kind+" "+title,re.I):review.append("employment type")
    if exp["gap"]>6 and (not exp["conditional"] or exp["gap"]>12 and not exp["credit"]):missing.append("experience shortfall")
    elif exp["gap"]>0 or exp["conditional"]:review.append("experience equivalency")
    if not exp["gap"] and not exp["conditional"]:result["stage"]="experience qualified"
    if "Excel" in skills and re.search(r"data analyst|reporting|research analyst|analytical|business analyst|insights analyst",title,re.I):
        anchor.add("Excel")
    if not anchor:return stop("no demonstrated technical overlap")
    if not title_signal and not set(skills)&{"SQL","MySQL","PostgreSQL","MariaDB","Linux","Tableau","Power BI","Microsoft 365","Active Directory","Windows Server","ETL","data modeling","migration","data validation","support","requirements","testing"}:
        return stop("incidental duty only")
    if not title_signal and not re.search(r"(?:analyst|administrat|research|database|operations|technician|implementation|analytics|migration|support|data|systems|specialist|application|integration|testing|quality|reporting|technology|business intelligence)",title,re.I):
        if not re.search("database|db[a ]|data (?:quality|migration|conversion|integration|validation|modeling)|mariadb|mysql|postgres|business requirements|SQL (?:queries|scripts)|dashboards|linux servers|user accounts|application support", " ".join(duties),re.I):return stop("unrelated primary duties")
    if not title_signal and re.search("data center|field service|security officer|personnel|investor relations|supply chain planner|marketing|construction|graph(ic)? designer|real estate|buyer|investment |healthcare provider|credit analyst|manufacturing|store |driver|facilities|executive assistant|sales development|legal |regulatory affairs|pharmacy|medical director|human resources manager|electrical|procurement|dental|clinical research coordinator|investigator|quantitative developer|ai inference|developer advocate|site reliability|full stack|fullstack|devops|video editor",title,re.I):
        return stop("unrelated primary duties")
    if re.search(r"\b(?:head|lead|senior|sr|manager|architect|supervisor|staff|principal|iii|iv)\b",title,re.I) and (not title_signal or len(anchor)<2):
        return stop("senior scope outside role family")
    if re.search(r"technical support|help desk|user support|systems? admin|system support|desktop support",title,re.I) and exp["months"] and exp["months"]>cv["professional_months"]:
        if exp["months"]-cv["professional_months"]>6:missing.append("role tenure")
        else:review.append("role tenure")
    if re.search(r"\b(?:clearance|certification required|marketing analytics|new grad program|clinical|Epic|Oracle|SAP|Salesforce|Workday|Peoplesoft|EMR|EHR|Banner|Intune|GIS|Pega|claims|enterprise architect|network administrator|software implementation|trading|AWS|SAS|machine learning|security engineer|quantitative|nurse|security operations|oncology|technician,? data center)\b",title,re.I):
        review.append("specialist domain")
    if not title_signal and len(anchor)<2 and not re.search("SQL|MySQL|PostgreSQL|Power BI|Tableau|Linux|Microsoft 365", " ".join(skills),re.I):return stop("insufficient evidence of fit")
    if not duties and not title_signal:return stop("no related duties or role")
    if not duties:review.append("duties unclear")
    if re.search(r"schedule,? monitor and troubleshoot recurring jobs|build and maintain production.grade|(?:create|manage|build) (?:and (?:maintain|operate) )?distributed (?:systems|infrastructure)|(?:operate|deploy|maintain) .{0,25}Kubernetes|scalable production services",body,re.I):
        review.append("operations scope")
    if re.search(r"\b(?:government security|aerospace|aircraft|pharmacy|health information management|automotive|financial modeling|casino|stock market|pricing analyst|network security|banking operations|clinical applications|regulatory reporting|procurement|underwriting|quality control|billing analyst|risk management|quality engineer|IT auditor|medical records|health economics|marketing analyst|financial analyst|research scientist|payroll)\b",title,re.I):
        review.append("industry scope")
    if title_signal and re.search("engineering|engineer|developer",title,re.I) and not re.search("database|support|data conversion|sql|Linux|Postgres|application analyst",title,re.I) and not duties:return stop("role without related responsibilities")
    if not proof and not req:review.append("mandatory criteria unclear")
    if re.search(r"\b(?:software development kit|SDKs?|network multicast|multicast networking|system administration of Oracle|Windows 7 certification|ITSM platform|Bloomberg Terminal|electrical CAD|HRIS|Workday EIBs|ADP Workforce|JCL|clinical pharmacy|pharmacy benefit management|Raiser's Edge|enterprise resource planning|HIPAA compliance|EDI transactions?|CDM certification|Production Kubernetes|senior leadership team)\b",
                 " ".join(line for line,mode in parts if mode=="required"),re.I):
        review.append("specialized technology or workflow")
    if unresolved:review.append("unresolved requirement")
    if not req and exp["months"] is None:review.append("no explicit minimum")
    if len(anchor)<2 and not (title_signal and set(req)&{"Excel"} and duties and exp["months"] is not None) and not (set(skills)&{"SQL","Linux","PostgreSQL","MySQL","Microsoft 365","Windows Server","Active Directory","Tableau","Power BI","Python"} and len(skills)>=2):review.append("limited evidence")
    if not title_signal and re.search(r"software engineer|developer|full stack|security engineer|site reliability|devops|data scien|product management|infrastructure engineer",title,re.I):review.append("scope of engineering work")
    if not title_signal and len(duties)<2 and not (len(set(req)&set(skills))>=2 and len(anchor)>=3) and not ({"SQL","Tableau","Power BI","Linux","MySQL","PostgreSQL"}&anchor and len(anchor)>=2):review.append("transferable duties")
    if re.search(r"\b(?:software engineer|data engineer|programmer|develop(?:er|ment engineer)|architect|engineer(?:ing)?,? data|analytics engineer|data scien\w+|sre|research engineer)\b",title,re.I):review.append("production engineering scope")

    if not title_signal and len(anchor)<2 and (not duties or not re.search(r"analyst|data|implementation|support|systems|administrat|research",title,re.I)):return stop("incidental duty only")
    if exp["months"] is None and req and not (len(anchor)>=3 and len(duties)>=2 and len(req)>=2) and not re.search(r"\b(entry.level|new grad\w*|junior|no (?:prior )?experience|associate|early.career)\b",title+"\n"+body,re.I):review.append("seniority unclear")
    if result["stage"]=="experience qualified" and not missing and not review:result["stage"]="technical match"
    if s=="Restricted":return stop("explicit eligibility or sponsorship restriction")
    if result["stage"]=="technical match":result["stage"]="sponsorship cleared"
    if not anchor or (len(anchor)==1 and not duties and len(skills)<2):return stop("insufficient evidence of fit")
    if missing and not set(skills)&{"SQL","Linux","PostgreSQL","MySQL","Microsoft 365","Windows Server","Active Directory","Tableau","Power BI","Python","MariaDB","ETL","Bash","data validation","support","data modeling","migration"}:return stop("insufficient evidence of fit")
    if not title_signal and len(anchor)<2 and missing:return stop("insufficient evidence of fit")
    if not title_signal and not re.search(r"database|research|support|report|system|analyst|data|implementation|operations|access|integration|technician|information|technology|quality|migration|insights|analytics",title,re.I) and not (len(duties)>1 and len(anchor)>=2):
        return stop("incidental duty only")
    if not title_signal and re.search(r"program manager|product marketing|vehicle|relationship|lab technician|warehouse associate|content creator|tax associate|talent acquisition|grant writer|lending|business development|civil engineer", title,re.I):return stop("unrelated primary duties")
    if missing and "senior scope" in missing and ("experience shortfall" in missing or len(missing)>2):return stop("senior scope and mandatory gaps")
    if re.search(r"\b(?:data center|tactical|outbound sales|operations associate|customer success|credit policy|computer vision|hardware validation|equipment technician)\b",title,re.I) and len(anchor)<2:return stop("incidental duty only")
    if not title_signal and len(anchor)<2 and exp["months"] and exp["months"]>cv["hands_on_months"]:return stop("insufficient evidence of fit")
    if missing:result["category"]=STRETCH
    elif review:result["category"]=POTENTIAL
    else:result.update(stage="strong",category=STRONG)
    result.update(score=len(anchor)*3+min(len(duties),5)+int(title_signal)*4+len(set(req)&set(skills))-2*len(missing)-len(review))
    return stop(" | ".join(missing+review) or "all identified mandatory checks met")

