# Repair only local importer programmes attached to our NPK source records.
sqlite3 npk /db/NpkDb.sqlite
set ids [npk eval {SELECT DISTINCT stationId FROM CsChannel
 WHERE channelSourceId=1 AND (channelBits&256)!=0 AND stationId>0 AND stationId<2147483647}]
npk close
sqlite3 pg /db/PgDb.sqlite
set repaired 0
pg eval {BEGIN IMMEDIATE}
foreach stationId $ids {
 pg eval {UPDATE program SET tmsId=(32766<<48)|programId
  WHERE (tmsId IS NULL OR tmsId=0) AND programId IN
   (SELECT programId FROM showing WHERE stationId=$stationId)}
 incr repaired [pg changes]
}
pg eval {COMMIT}
puts "OPENTE3_LOCAL_EPG_IDS repaired=$repaired"
pg close
exit
