students<-data.frame(
  name=c("Jhony","Mary","Peter","Jane"),
  Mathematics=c(75,80,65,90),
  English=c(70,85,75,95),
  Science=c(80,90,70,85)
)

print(students)

for(subjects in students[2:4]){
  print(mean(subjects))
}

for(subject in names(students)[2:4]){
  average<-mean(students[[subject]])
  print(paste(subject,"average", average))
}
for(i in 1:nrow(students)){
  print(paste(
    students$name[i],"scored",
    students$Mathematics[i]
  ))
}

for (subject in names(students)[2:4]){
  average<-mean(students[[subject]])
  print(paste(subject ,"average", average))
}